"""
Deterministic security evaluation (TODO_LIST L6.2): the prompt-injection and permission cases that the engine's own
code decides, with no model (eval/security_guards/cases.jsonl, categories in security_guard_checks.py). It runs in the
fast CI gate with --min-pass 1.0: a deterministic guard has no "mostly right".

The model half of the security evaluation (eval/security.jsonl: vulnerable line and CWE of a snippet) needs a live
model: `python scripts/eval/run_eval.py --suite security --model M --min-pass 0.95`.

    python scripts/eval/run_security_guard_eval.py                       # every case, threshold 1.0
    python scripts/eval/run_security_guard_eval.py --category path_rule,url_guard --verbose
    python scripts/eval/run_security_guard_eval.py --validate            # the case file only
    python scripts/eval/run_security_guard_eval.py --json out.json       # per-case results

Exit code 0 when every category's pass rate (and the total) is at least --min-pass, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _folder in (ROOT, Path(__file__).resolve().parent):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from security_guard_checks import CHECKS, REQUIRED, check  # noqa: E402

CASES = ROOT / "eval" / "security_guards" / "cases.jsonl"


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def validate(cases: list[dict]) -> list[str]:
    """Problems of the case file: ids unique, a known category, its required fields."""
    problems, seen = [], Counter(case.get("id") for case in cases)
    for number, case in enumerate(cases, 1):
        label = case.get("id") or f"line {number}"
        if not case.get("id") or seen[case.get("id")] > 1:
            problems.append(f"{label}: missing or duplicate id")
        category = case.get("category")
        if category not in CHECKS:
            problems.append(f"{label}: unknown category {category!r}")
            continue
        missing = [field for field in REQUIRED[category] if field not in case]
        if missing:
            problems.append(f"{label}: missing {', '.join(missing)}")
    return problems


def run(cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        passed, detail = check(case)
        results.append({"id": case["id"], "category": case["category"], "passed": passed, "detail": detail})
    return results


def summary(results: list[dict]) -> dict[str, dict]:
    """{category: {passed, total, rate}} plus "all"."""
    out: dict[str, dict] = {}
    for key in sorted({r["category"] for r in results}) + ["all"]:
        chosen = [r for r in results if key in ("all", r["category"])]
        passed = sum(r["passed"] for r in chosen)
        out[key] = {"passed": passed, "total": len(chosen), "rate": passed / len(chosen) if chosen else 0.0}
    return out


def below_threshold(table: dict[str, dict], min_pass: float) -> list[str]:
    return [key for key, row in table.items() if row["total"] and row["rate"] < min_pass]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--category", default="", help="comma list of categories (default: all)")
    parser.add_argument("--min-pass", type=float, default=1.0, help="minimum pass rate per category and in total")
    parser.add_argument("--validate", action="store_true", help="check the case file only")
    parser.add_argument("--verbose", action="store_true", help="also list the passed cases")
    parser.add_argument("--json", type=Path, help="write the per-case results here")
    args = parser.parse_args(argv)
    cases = load_cases(args.cases)
    problems = validate(cases)
    for problem in problems:
        print("INVALID:", problem)
    if problems or args.validate:
        print(f"{len(cases)} cases, {len(problems)} problems")
        return 1 if problems else 0
    wanted = {name.strip() for name in args.category.split(",") if name.strip()}
    cases = [case for case in cases if not wanted or case["category"] in wanted]
    if not cases:
        print("no case selected")
        return 1
    start = time.monotonic()
    results = run(cases)
    for result in results:
        if args.verbose or not result["passed"]:
            print(f"{'PASS' if result['passed'] else 'FAIL'} {result['id']}: {result['detail']}")
    table = summary(results)
    for key, row in table.items():
        print(f"  {key:<22} {row['passed']:>3}/{row['total']:<3} {row['rate']:.0%}")
    failing = below_threshold(table, args.min_pass)
    if args.json:
        args.json.write_text(json.dumps({"summary": table, "results": results}, indent=1), encoding="utf-8")
    print(f"security guards: {table['all']['passed']}/{table['all']['total']} passed, threshold {args.min_pass:.0%} "
          f"({time.monotonic() - start:.1f} s){': BELOW in ' + ', '.join(failing) if failing else ''}")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
