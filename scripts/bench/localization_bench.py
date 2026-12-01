"""
How fast and how well CarlEgid finds the files a coding task must change (TODO_LIST.md CA-1), with no model and no
GPU: the deterministic part of the localization a coding turn runs first (engine/coding/analysis/localization,
the same `localize()` the turn calls; ask=None, the model picks are left out).

Every v2 task (bench/suite_v2) is prepared as the coding benchmark prepares it (its repo/ with its git history); the
gold files are the existing non-test files its reference solution changes or deletes. Each task runs in three
conditions:

  named     the prompt as written (most prompts name the file: the easy case)
  blind     the prompt with every file path removed ("in the code"): the search must come from the words
  trigger   whether a coding turn would localize at all (the turn's own bug / feature request test)
  trigger_refactor  whether it would localize only with agent.localization_refactor (CA-10: a refactor-only request,
                    deterministic only); "refactor" in the summary = those tasks' hit@1 with the index, no model call

and in two project states: "scan" (no repository index yet, the first turn on a new project) and "index" (the index
built, the later turns). Reported: hit@1, hit@3, all gold files in the top 5, MRR, the localization's seconds.

Held-out sets (the v2 tasks are the ones the ranking was tuned on):
  --suite micro          the micro suite's tasks
  --history REPO [...]   real repositories: each recent commit that changes 1-5 existing non-test code files is a
                         task, its message the request, the project its parent (read with `git archive`: the
                         repository itself is not touched); --commits N per repository
  --baseline-ranking F   the same run with another ranking module (e.g. `git show HEAD~1:<ranking.py>` saved to F)
                         next to the current one, rows "base_*"

    python scripts/bench/localization_bench.py [--json out.json] [--tasks 01_invoice_rounding ...]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import importlib.util
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT), str(PROJECT / "scripts" / "bench")]

from coding_bench_tasks import _is_test_path, load_tasks, prepare_workdir  # noqa: E402

PATH_WORD = re.compile(r"(?<![\w])[`'\"]?(?:[\w.-]+/)*[\w-]+\.(?:py|js|mjs|ts|tsx|go|rs|java|c|h|toml|ini|cfg|json)"
                       r"[`'\"]?")


def gold_files(task) -> list[str]:
    """Existing non-test files the reference solution changes or deletes (new files cannot be found)."""
    solution, repo = task.path / "solution", task.path / "repo"
    found = set()
    for path in solution.rglob("*"):
        relative = path.relative_to(solution).as_posix()
        if path.is_file() and relative != ".deleted" and (repo / relative).is_file():
            found.add(relative)
    deleted = solution / ".deleted"
    if deleted.is_file():
        found.update(line.strip() for line in deleted.read_text().splitlines() if line.strip())
    return sorted(path for path in found if not _is_test_path(path) and (repo / path).is_file())


def blind(prompt: str) -> str:
    return PATH_WORD.sub("the code", prompt)


def triggers(prompt: str) -> bool:
    from engine.coding.analysis.localization.turn import bug_or_feature

    return bool(bug_or_feature(prompt))


def triggers_refactor(prompt: str) -> bool:
    """Localized only with agent.localization_refactor on (a refactor-only request: renames, splits, migrations)."""
    from engine.coding.analysis.localization.turn import refactor_only

    return bool(refactor_only(prompt))


def score(ranked: list[str], gold: list[str]) -> dict:
    ranks = [ranked.index(path) + 1 for path in gold if path in ranked]
    first = min(ranks) if ranks else 0
    return {"hit1": first == 1, "hit3": 0 < first <= 3, "all5": len(ranks) == len(gold) and max(ranks) <= 5,
            "rr": 1.0 / first if first else 0.0, "ranked": ranked[:5]}


CODE = (".py", ".js", ".mjs", ".ts", ".tsx", ".go", ".rs", ".java", ".c", ".cc", ".cpp", ".h", ".kt", ".rb", ".php")


def history_tasks(repo: Path, scratch: Path, commits: int) -> list[tuple[str, Path, str, list[str]]]:
    """(id, project folder at the parent, request, gold) for the repository's recent small commits."""
    log = subprocess.run(["git", "-C", str(repo), "log", "--no-merges", "--format=%H", f"-{commits * 4}"],
                         capture_output=True, text=True, check=True).stdout.split()
    tasks = []
    for sha in log:
        if len(tasks) >= commits:
            break
        changed = subprocess.run(["git", "-C", str(repo), "diff-tree", "--no-commit-id", "-r", "--name-status", sha],
                                 capture_output=True, text=True).stdout.splitlines()
        gold = sorted(line.split("\t")[-1] for line in changed if line[:1] in "MD" and line.endswith(CODE)
                      and not _is_test_path(line.split("\t")[-1]))
        if not 1 <= len(gold) <= 5:
            continue
        message = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%B", sha],
                                 capture_output=True, text=True).stdout.strip()
        if len(message.split()) < 4:
            continue
        work = scratch / f"{repo.name}-{sha[:10]}"
        work.mkdir(parents=True)
        archive = subprocess.run(["git", "-C", str(repo), "archive", f"{sha}^"], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(work)], input=archive, check=True)
        subprocess.run(["git", "init", "-q", str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(work), "-c", "user.name=bench", "-c", "user.email=bench@example.invalid",
                        "commit", "-qm", "parent"], check=True)
        tasks.append((f"{repo.name}@{sha[:8]}", work, message[:2000], gold))
    return tasks


def baseline_ranking(path: str):
    spec = importlib.util.spec_from_file_location("baseline_ranking", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.rank_files


async def one(root: Path, prompt: str, state: str, ranking=None) -> tuple[list[str], float]:
    from engine.coding import repo_index
    from engine.coding.analysis.localization import picks
    from engine.coding.analysis.localization.picks import localize
    from engine.coding.analysis.localization.ranking import ProjectFacts, rank_files

    picks.rank_files = ranking or rank_files

    if state == "index":
        index = repo_index.ready_index(root, wait_s=60.0)
        facts = ProjectFacts(root, index)
    else:
        facts = ProjectFacts(root, None)
    started = time.perf_counter()
    result = await localize(root, prompt, ask=None, facts=facts)
    return [candidate.path for candidate in result.files], time.perf_counter() - started


def summary(rows: list[dict], key: str) -> dict:
    picked = [row[key] for row in rows]
    count = len(picked) or 1
    return {"tasks": len(picked), "hit1": round(sum(r["hit1"] for r in picked) / count, 3),
            "hit3": round(sum(r["hit3"] for r in picked) / count, 3),
            "all5": round(sum(r["all5"] for r in picked) / count, 3),
            "mrr": round(sum(r["rr"] for r in picked) / count, 3),
            "p50_s": round(statistics.median(r["seconds"] for r in picked), 3) if picked else 0,
            "max_s": round(max((r["seconds"] for r in picked), default=0), 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--suite", default="v2", choices=("v2", "micro"))
    parser.add_argument("--history", nargs="*", default=None)
    parser.add_argument("--commits", type=int, default=25)
    parser.add_argument("--baseline-ranking", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    rows = []
    rankings = [("", None)] + ([("base_", baseline_ranking(args.baseline_ranking))] if args.baseline_ranking else [])
    keys = [f"{prefix}{state}_{variant}" for prefix, _ in rankings for state in ("scan", "index")
            for variant in ("named", "blind")]
    with tempfile.TemporaryDirectory(prefix="carlegid-loc-") as scratch:
        os.environ["CARLEGID_REPO_INDEX_DIR"] = str(Path(scratch) / "index")
        work_items = []
        if args.history is not None:
            for repo in args.history:
                for task_id, work, prompt, gold in history_tasks(Path(repo), Path(scratch), args.commits):
                    work_items.append((task_id, "history", "", work, prompt, gold))
        else:
            for task in load_tasks(args.suite, args.tasks):
                gold = gold_files(task)
                if gold:
                    work = Path(scratch) / task.id
                    prepare_workdir(task, work)
                    work_items.append((task.id, task.category, task.spec.get("language"), work,
                                       str(task.spec.get("prompt") or ""), gold))
        for task_id, category, language, work, prompt, gold in work_items:
            row = {"task": task_id, "category": category, "language": language, "gold": gold,
                   "trigger": triggers(prompt), "trigger_blind": triggers(blind(prompt)),
                   "trigger_refactor": triggers_refactor(prompt)}
            for prefix, ranking in rankings:
                for state in ("scan", "index"):
                    for variant, text in (("named", prompt), ("blind", blind(prompt))):
                        ranked, seconds = asyncio.run(one(work, text, state, ranking))
                        row[f"{prefix}{state}_{variant}"] = {**score(ranked, gold), "seconds": round(seconds, 3)}
            rows.append(row)
    refactor = [row for row in rows if row["trigger_refactor"]]
    report = {"tasks": len(rows), "trigger": round(sum(r["trigger"] for r in rows) / max(1, len(rows)), 3),
              "trigger_blind": round(sum(r["trigger_blind"] for r in rows) / max(1, len(rows)), 3),
              "trigger_refactor": round(len(refactor) / max(1, len(rows)), 3),
              "untriggered": [row["task"] for row in rows if not row["trigger"]],
              "refactor": {"tasks": [row["task"] for row in refactor],
                           **{key: summary(refactor, key) for key in ("scan_named", "index_named")}},
              **{key: summary(rows, key) for key in keys}}
    print(json.dumps(report, indent=1))
    for row in rows:
        marks = " ".join(f"{key}={'#' if row[key]['hit1'] else ('+' if row[key]['hit3'] else '-')}" for key in keys)
        trig = "y" if row["trigger"] else ("r" if row["trigger_refactor"] else "n")
        print(f"{row['task']:32} trig={trig} {marks}  gold={row['gold']}"
              f"  blind-index-top={row['index_blind']['ranked'][:3]}")
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": report, "rows": rows}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
