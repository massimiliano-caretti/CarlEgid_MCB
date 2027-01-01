"""
Offline measures of agent.test_evidence (engine/coding/assist/test_evidence/; docs/research/2026-12-22-test-writing.md).

No model call, no network, no live engine. Three measures:

  witness   (default) for every bench task graded by mutation (bench/suite_*/*/task.yaml, check.kind: mutation): the
            observed-behaviour note built for its prompt, its size, and how many of the task's HIDDEN mutants
            (hidden/mutants.yaml) it tells apart from the original - the same calls made on the mutant
            (observe(same_calls=...)) give a different line among the ones the note SHOWS ("shown") or among all the
            rows the harness recorded ("all", the upper bound). A test that copies a shown line kills that mutant.
            The grading asks for a 0.8 kill ratio.
  general   (--general) the same witness count with CarlEgid's OWN mutation operators (engine/coding/verification/
            mutation: python_mutants / js_mutants on every line) over every Python and JavaScript source module of
            the bench repos, test-writing or not: a measure the harness was never tuned on. Equivalent mutants
            (same behaviour) exist, so 100% is not reachable.
  traces    (--traces RUN [RUN...]) what the recorded arms spent: per test-writing task, the tokens and decode seconds
            of the step that wrote the test file, the tests failing at the first run, and the tokens spent after it.

Runs the bench's OWN code (bench/suite_*/*/repo, our files) in plain subprocesses in temporary copies.

    python scripts/bench/test_evidence_replay.py                     # witness table (about 10 s)
    python scripts/bench/test_evidence_replay.py --general           # + own operators on every bench module
    python scripts/bench/test_evidence_replay.py --traces ~/CarlEgid_staging/ca0-new3arm-r1/work/bench/runs/*
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from engine.coding.assist.probes.runner.execution import local_executor  # noqa: E402
from engine.coding.assist.test_evidence import named_sources, pins_current, writes_tests  # noqa: E402
from engine.coding.assist.test_evidence.api import read_module  # noqa: E402
from engine.coding.assist.test_evidence.card import all_rows, shown_rows, table_note  # noqa: E402
from engine.coding.assist.test_evidence.kit import kit_note  # noqa: E402
from engine.coding.assist.test_evidence.observe import observe  # noqa: E402

CHARS_PER_TOKEN = 3.5                 # the project's estimate (engine/agents/virtual_context/archive.py)
SOURCES = {".py", ".js", ".mjs", ".cjs"}
MAX_OWN_MUTANTS = 25                  # per module, evenly spread (--general)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|[._-](test|spec)\.[cm]?[jt]s$")


def tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)


def mutation_tasks(bench: Path) -> list[Path]:
    found = []
    for task_yaml in sorted(bench.glob("suite_*/*/task.yaml")):
        task = yaml.safe_load(task_yaml.read_text(encoding="utf-8")) or {}
        if (task.get("check") or {}).get("kind") == "mutation":
            found.append(task_yaml.parent)
    return found


async def _observe(root: Path, files: list[str], same_calls=None):
    folder = Path(tempfile.mkdtemp(prefix="tw_replay_"))
    try:
        return await observe(root, files, local_executor, folder, python=sys.executable, same_calls=same_calls)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def _witnessed(repo: Path, files: list[str], base, rel: str, source: str) -> tuple[bool, bool]:
    """(a shown line differs, any recorded row differs) when `rel` holds `source` instead of the original."""
    copy = Path(tempfile.mkdtemp(prefix="tw_mutant_"))
    try:
        shutil.copytree(repo, copy / "repo")
        (copy / "repo" / rel).write_text(source, encoding="utf-8")
        mutated = all_rows(await _observe(copy / "repo", files, same_calls=base))
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    shown, recorded = shown_rows(base), all_rows(base)
    return (any(mutated.get(k) != v for k, v in shown.items()),
            any(mutated.get(k) != v for k, v in recorded.items()))


async def witness_task(task_dir: Path, mutants_file: str = "hidden/mutants.yaml") -> dict:
    task = yaml.safe_load((task_dir / "task.yaml").read_text(encoding="utf-8"))
    prompt, repo = task.get("prompt") or "", task_dir / "repo"
    files = named_sources(repo, prompt)
    apis = [api for api in (read_module(repo, rel) for rel in files) if api is not None and api.names]
    base = await _observe(repo, files)
    note, kit = table_note(base), kit_note(repo, prompt, apis, pins_current(prompt))
    mutants = yaml.safe_load((task_dir / mutants_file).read_text(encoding="utf-8")) or []
    rows = []
    for mutant in mutants:
        text = (repo / mutant["file"]).read_text(encoding="utf-8")
        if mutant["find"] not in text:
            rows.append({"id": mutant["id"], "shown": None, "all": None})
            continue
        shown, recorded = await _witnessed(repo, files, base, mutant["file"],
                                           text.replace(mutant["find"], mutant["replace"], 1))
        rows.append({"id": mutant["id"], "shown": shown, "all": recorded})
    return {"task": f"{task_dir.parent.name}/{task_dir.name}", "writes_tests": writes_tests(prompt),
            "pins_current": pins_current(prompt), "files": files, "calls": base.rows, "seconds": base.seconds,
            "note_chars": len(note), "note_tokens": tokens(note), "kit_chars": len(kit), "kit_tokens": tokens(kit),
            "mutants": rows, "not_run": base.not_run}


def _own_mutants(rel: str, text: str) -> list:
    from engine.coding.verification.mutation.js_sites import js_mutants
    from engine.coding.verification.mutation.py_sites import python_mutants
    lines = set(range(1, text.count("\n") + 2))
    mutants = python_mutants(rel, text, lines) if rel.endswith(".py") else js_mutants(rel, text, lines)
    if len(mutants) <= MAX_OWN_MUTANTS:
        return mutants
    step = len(mutants) / MAX_OWN_MUTANTS
    return [mutants[int(i * step)] for i in range(MAX_OWN_MUTANTS)]


async def general_module(repo: Path, rel: str) -> dict | None:
    base = await _observe(repo, [rel])
    text = (repo / rel).read_text(encoding="utf-8")
    if not base.rows:                     # nothing could be called: every mutant of the module is missed
        missed = sum(1 for m in _own_mutants(rel, text) if m.source and m.source != text)
        return {"module": rel, "calls": 0, "mutants": missed, "shown": 0, "all": 0, "note_chars": 0} if missed else None
    shown = recorded = total = 0
    for mutant in _own_mutants(rel, text):
        if not mutant.source or mutant.source == text:
            continue
        seen, any_row = await _witnessed(repo, [rel], base, rel, mutant.source)
        total += 1
        shown += seen
        recorded += any_row
    return {"module": rel, "calls": base.rows, "mutants": total, "shown": shown, "all": recorded,
            "note_chars": len(table_note(base))}


async def general(bench: Path) -> list[dict]:
    results = []
    for repo in sorted(bench.glob("suite_*/*/repo")):
        for path in sorted(repo.rglob("*")):
            rel = path.relative_to(repo).as_posix()
            if (path.suffix not in SOURCES or TEST_PATH.search(rel) or "node_modules" in rel
                    or read_module(repo, rel) is None):
                continue
            row = await general_module(repo, rel)
            if row is not None:
                results.append({"task": f"{repo.parent.parent.name}/{repo.parent.name}", **row})
    return results


# --------------------------------------------------------------------------- #
# Recorded runs (reading only)
# --------------------------------------------------------------------------- #

FAILED = re.compile(r"(\d+) failed")


def _test_write(call: dict) -> bool:
    for tool in call.get("tool_calls") or []:
        arguments = tool.get("arguments") or {}
        if tool.get("name") == "write_file" and TEST_PATH.search(str(arguments.get("path") or "")):
            return True
    return False


def trace_costs(trace: Path) -> dict:
    rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line.strip()]
    calls = [r for r in rows if r.get("type") == "call"]
    elapsed, first_write, first_run, after_run = 0.0, None, None, 0
    for call in calls:
        durations = call.get("durations_ns") or {}
        if isinstance(durations, str):
            durations = json.loads(durations.replace("'", '"'))
        out = int(call.get("eval_count") or 0)
        if first_write is None and _test_write(call):
            first_write = {"tokens": out, "decode_s": round(durations.get("eval_duration", 0) / 1e9, 1),
                           "ends_at_s": round(elapsed + durations.get("total_duration", 0) / 1e9, 1)}
        if first_run is not None:
            after_run += out
        for message in call.get("messages") or []:
            text = str(message.get("content") or "") if isinstance(message, dict) else ""
            if first_run is None and message.get("role") == "tool" and FAILED.search(text) and "passed" in text:
                first_run = int(FAILED.search(text).group(1))
        elapsed += durations.get("total_duration", 0) / 1e9
    return {"calls": len(calls), "seconds": round(elapsed, 1), "first_write": first_write,
            "failed_at_first_run": first_run, "tokens_after_first_run": after_run}


def traces(runs: list[Path], tasks: list[str]) -> list[dict]:
    results = []
    for run in runs:
        for task in tasks:
            for trace in sorted((run / task / "traces").glob("*.jsonl")) if (run / task).is_dir() else []:
                results.append({"run": run.name, "task": task, **trace_costs(trace)})
    return results


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def _ratio(rows: list[dict], key: str) -> str:
    done = [r for r in rows if r[key] is not None]
    return f"{sum(bool(r[key]) for r in done)}/{len(done)}"


def report(witness: list[dict], own: list[dict], recorded: list[dict]) -> str:
    lines = ["# agent.test_evidence - offline replay", "",
             "## Hidden mutants told apart by the observed-behaviour note", "",
             "| task | pins current | files | calls | seconds | note tokens | kit tokens | shown | all rows |",
             "|---|---|---|---|---|---|---|---|---|"]
    for row in witness:
        lines.append(f"| {row['task']} | {'yes' if row['pins_current'] else 'no'} | {', '.join(row['files'])} | "
                     f"{row['calls']} | {row['seconds']} | {row['note_tokens']} | {row['kit_tokens']} | "
                     f"{_ratio(row['mutants'], 'shown')} | {_ratio(row['mutants'], 'all')} |")
    for row in witness:
        missed = [m["id"] for m in row["mutants"] if m["shown"] is False]
        if missed:
            lines.append(f"- {row['task']}: not shown: {', '.join(missed)}")
    if own:
        total = sum(r["mutants"] for r in own)
        shown, recorded_all = sum(r["shown"] for r in own), sum(r["all"] for r in own)
        called = [r for r in own if r["calls"]]
        called_total = sum(r["mutants"] for r in called)
        lines += ["", "## CarlEgid's own mutation operators over every bench module", "",
                  f"{len(own)} modules, {total} mutants: shown {shown} ({100 * shown / max(total, 1):.0f}%), "
                  f"all rows {recorded_all} ({100 * recorded_all / max(total, 1):.0f}%); "
                  f"{len(called)} modules called ({called_total} mutants), "
                  f"{len(own) - len(called)} with no call at all", "",
                  "| task | module | calls | mutants | shown | all rows | note chars |", "|---|---|---|---|---|---|---|"]
        for row in own:
            lines.append(f"| {row['task']} | {row['module']} | {row['calls']} | {row['mutants']} | {row['shown']} | "
                         f"{row['all']} | {row['note_chars']} |")
    if recorded:
        lines += ["", "## What the recorded arms spent", "",
                  "| run | task | calls | seconds | test write tokens | its decode s | written by s | failed at first "
                  "run | tokens after it |", "|---|---|---|---|---|---|---|---|---|"]
        for row in recorded:
            write = row["first_write"] or {}
            lines.append(f"| {row['run']} | {row['task']} | {row['calls']} | {row['seconds']} | "
                         f"{write.get('tokens', '-')} | {write.get('decode_s', '-')} | {write.get('ends_at_s', '-')} | "
                         f"{row['failed_at_first_run'] if row['failed_at_first_run'] is not None else '-'} | "
                         f"{row['tokens_after_first_run']} |")
    return "\n".join(lines) + "\n"


async def main_async(args) -> str:
    bench = Path(args.bench)
    tasks = mutation_tasks(bench)
    witness = [await witness_task(task) for task in tasks]
    if args.fixtures:
        witness += [await witness_task(task, "mutants.yaml")
                    for task in sorted(p.parent for p in Path(args.fixtures).glob("*/mutants.yaml"))]
    own = await general(bench) if args.general else []
    names = [f"v2/{t.name}" for t in tasks if t.parent.name == "suite_v2"] + list(args.task or [])
    recorded = traces([Path(r) for r in args.traces], names) if args.traces else []
    if args.json:
        return json.dumps({"witness": witness, "general": own, "traces": recorded}, indent=1, default=str)
    return report(witness, own, recorded)


def main(argv: list[str] | None = None) -> int:
    sys.dont_write_bytecode = True                 # the bench repos it reads stay as they are: no __pycache__
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"    # nor from the subprocesses it starts (the harness also runs -B)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bench", default=str(ROOT / "bench"))
    parser.add_argument("--general", action="store_true", help="also CarlEgid's own operators on every bench module")
    parser.add_argument("--traces", nargs="*", help="recorded run folders (<run>/v2/<task>/traces/*.jsonl)")
    parser.add_argument("--task", action="append", help="one more task folder to read in the runs (e.g. v2/20_...)")
    parser.add_argument("--fixtures", help="also every <dir>/*/ with task.yaml, repo/ and mutants.yaml (development "
                                           "fixtures, e.g. tests/fixtures/test_evidence_dev)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    print(asyncio.run(main_async(args)), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
