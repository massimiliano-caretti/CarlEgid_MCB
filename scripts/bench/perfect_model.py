"""
Does CarlEgid ever stand in the way of a model that makes no mistake? Offline: every development task of the coding
suite is run as a whole turn through the real ChatRunner with a scripted model that reads the files, writes exactly the
task's reference solution (small edit_file calls, write_file for new files), runs the tests and answers. The hidden
tests then grade the work. No GPU, no Ollama, no network, no real data.

What it finds is a defect of the harness by construction, never of the model:
  failed      the hidden tests fail although the model wrote the solution
  changed     a file of the solution is not what the model wrote
  refused     a tool call of the script answered with an error
  extra       steps asked of the model after its final answer, with the text that asked for them (a real 9B pays 8-60 s each)
  red         run_tests says red (or proves nothing) on the solution

A good model does not always work in the same order, so the same solution is written in several ways (WAYS): --way.

    python scripts/bench/perfect_model.py [--suite v2] [--tasks 01 02 ...] [--way edits ...] [--jobs 4] [--json FILE]
                                          [--setting S.K=V]

The held-out suites are refused: a defect found there would tune CarlEgid on them.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(ROOT / "scripts" / "bench")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

SUITES = ("v2", "micro")
WAYS = {
    "edits": "read the files, small edit_file calls in the order of the paths, new files with write_file, run_tests",
    "whole": "every file written whole with write_file",
    "backwards": "the edits in the opposite order (new files and importers change places)",
    "multi": "one multi_edit per file",
    "patch": "one apply_patch with the diff of every file",
    "shell": "the files written from the shell (cat > file) and the project's own test command in run_shell",
    "red_first": "run_tests before the first edit too",
    "untested": "no test run, and an answer that says so",
}
MAX_EXTRA_SHOWN = 1200
CONTEXT_LINES = 2


def unique_edits(before: str, after: str) -> list[tuple[str, str]]:
    """(old_text, new_text) hunks turning before into after when applied in order, each old_text occurring once."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    edits, text = [], before
    for group in difflib.SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(CONTEXT_LINES):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        while True:                                     # wider context until it names one place of the current text
            wanted, replacement = "".join(old[i1:i2]), "".join(new[j1:j2])
            if wanted and text.count(wanted) == 1:
                break
            grown = False
            if i1 > 0 and j1 > 0 and old[i1 - 1] == new[j1 - 1]:
                i1, j1, grown = i1 - 1, j1 - 1, True
            if i2 < len(old) and j2 < len(new) and old[i2] == new[j2]:
                i2, j2, grown = i2 + 1, j2 + 1, True
            if not grown:
                return []
        edits.append((wanted, replacement))
        text = text.replace(wanted, replacement, 1)
    return edits if text == after else []


def solution_files(task, project: Path) -> dict[str, tuple[str | None, str | None]]:
    """path -> (text now, text in the solution) of every file the solution changes (None: not there)."""
    solution, files = task.path / "solution", {}
    for path in sorted(p for p in solution.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        relative = path.relative_to(solution).as_posix()
        if relative != ".deleted":
            target = project / relative
            before = target.read_text(encoding="utf-8") if target.exists() else None
            if before != (wanted := path.read_text(encoding="utf-8")):
                files[relative] = before, wanted
    deleted = solution / ".deleted"
    if deleted.is_file():
        files.update({line.strip(): ("", None) for line in deleted.read_text(encoding="utf-8").splitlines() if line.strip()})
    return files


def patch_of(name: str, before: str | None, wanted: str) -> str:
    lines = difflib.unified_diff((before or "").splitlines(keepends=True), wanted.splitlines(keepends=True),
                                 f"a/{name}" if before is not None else "/dev/null", f"b/{name}")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def write_calls(name: str, before: str | None, wanted: str, way: str) -> list[dict]:
    """The calls that turn one file into its solution."""
    from coding_turn_overhead import call

    if way == "shell":
        file = shlex.quote(name)
        end = "" if wanted.endswith("\n") else f" && truncate -s -1 {file}"
        body = wanted if wanted.endswith("\n") else wanted + "\n"
        folder = f"mkdir -p {shlex.quote(Path(name).parent.as_posix())} && " if "/" in name else ""
        return [call("run_shell", command=f"{folder}cat > {file} <<'END_OF_FILE'{end}\n{body}END_OF_FILE")]
    edits = unique_edits(before, wanted) if before is not None and way != "whole" else []
    if edits and way == "multi":
        return [call("multi_edit", path=name, edits=[{"old_text": a, "new_text": b} for a, b in edits])]
    return [call("edit_file", path=name, old_text=a, new_text=b) for a, b in edits] or \
        [call("write_file", path=name, content=wanted)]


def test_call(task, way: str) -> dict:
    from coding_turn_overhead import call

    command = str((task.spec.get("visible") or {}).get("command") or "pytest")
    return call("run_shell", command={"node": "node --test", "pytest": "python -m pytest -q"}.get(command, command)) \
        if way == "shell" else call("run_tests")


def solution_steps(task, project: Path, way: str = "edits") -> tuple[list[dict], dict[str, str | None]]:
    """The model's calls for the reference solution, and what each of its files must hold at the end (None: deleted)."""
    from coding_turn_overhead import call

    files = solution_files(task, project)
    reads = [call("read_file", path=name) for name, (before, wanted) in files.items() if before is not None and wanted is not None]
    written = {name: texts for name, texts in files.items() if texts[1] is not None}
    if way == "patch":
        writes = [[call("find_tools", query="apply_patch")], [call("apply_patch", patch="".join(patch_of(name, *texts) for name, texts in written.items()))]]
    else:
        writes = [write_calls(name, *texts, way) for name, texts in written.items()]
    if way == "backwards":
        writes.reverse()
    gone = [name for name, (_, wanted) in files.items() if wanted is None]
    removal = [call("run_shell", command="git rm -rq --ignore-unmatch " + " ".join(gone))] if gone else []
    tests = [] if way == "untested" else [test_call(task, way)]
    before = [call("run_tests")] if way == "red_first" else []
    return ([*before, *reads, *(step for group in writes for step in group), *removal, *tests],
            {name: wanted for name, (_, wanted) in files.items()})


def final_text(final: dict[str, str | None], way: str = "edits") -> str:
    tests = "I have not run the tests." if way == "untested" else "I ran the project's tests and they pass."
    return "Done. Changed: " + ", ".join(f"`{name}`" for name in final) + f". {tests}"


class PerfectModel:
    """The scripted steps, then the same final answer; every request after it is kept with what asked for it."""

    def __init__(self):
        from coding_turn_overhead import ScriptedModel

        self.inner = ScriptedModel()
        self.steps: list[dict] = []
        self.final = ""
        self.extra: list[str] = []
        self.results: list[tuple[str, str]] = []
        self.answered = False
        self.side = 0
        self.clock: list[tuple[str, float]] = []

    def load(self, steps: list[dict], final: str) -> None:
        self.steps, self.final = list(steps), final
        self.extra, self.results, self.answered, self.side, self.clock = [], [], False, 0, []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        from coding_turn_overhead import answer

        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            self.results = [(str(m.get("tool_name") or m.get("name") or ""), str(m.get("content") or ""))
                            for m in messages if m.get("role") == "tool"]
        if self.answered:
            self.extra.append(str(last.get("content") or "")[:MAX_EXTRA_SHOWN])
        chunk = self.steps.pop(0) if self.steps else answer(self.final)
        named = (chunk["message"].get("tool_calls") or [{}])[0].get("function", {}).get("name", "answer")
        self.clock.append((named, time.perf_counter()))
        self.answered = self.answered or "tool_calls" not in chunk["message"]

        async def stream():
            yield chunk
        return stream()

    async def chat(self, *args, **kwargs):
        self.side += 1
        return await self.inner.chat(*args, **kwargs)

    async def embed(self, *args, **kwargs):
        return await self.inner.embed(*args, **kwargs)


async def one_task(services, runner, model: PerfectModel, task, project: Path, way: str = "edits") -> dict:
    from coding_bench_grading import grade_any
    from coding_bench_tasks import prepare_workdir
    from coding_turn_overhead import MODEL, decisions_of
    from engine.agents.chat.request import ChatTurnRequest

    before = prepare_workdir(task, project)
    steps, final = solution_steps(task, project, way)
    model.load(steps, final_text(final, way))
    chat = services.conversations.create_conversation(model=MODEL)["id"]
    services.conversations.update_conversation(chat, code_folder=str(project))
    services.permissions.set_full_access(chat, True)
    started = time.perf_counter()
    async for _ in runner.stream_turn(ChatTurnRequest(conversation_id=chat, message=task.spec["prompt"], model=MODEL,
                                                          language="en", autonomous=True,
                                                          time_budget_s=float(task.time_budget_s))):
        pass
    seconds = time.perf_counter() - started
    marks = [("start", started), *model.clock, ("end", started + seconds)]
    waits = [[f"{a[0]} -> {b[0]}", round(b[1] - a[1], 1)] for a, b in zip(marks, marks[1:])]
    now = {name: (project / name).read_text(encoding="utf-8") if (project / name).is_file() else None for name in final}
    changed = {name: patch_of(name, wanted or "", now[name] or "")[:800] for name, wanted in final.items() if now[name] != wanted}
    grade = grade_any(task, project, before)
    results = model.results
    refused = [f"{name}: {text[:500]}" for name, text in results if text.lstrip().startswith("ERROR")]
    tests = [text for name, text in results if name == "run_tests"][1 if way == "red_first" else 0:]
    return {"task": task.key, "way": way, "passed": bool(grade["passed"]), "seconds": round(seconds, 1), "waits": waits, "changed": changed,
            "refused": refused, "extra": model.extra, "side": model.side, "steps_left": len(model.steps),
            "red": [text[:600] for text in tests if "ALL PASSED" not in text.split("\n")[0]],
            "check": "" if grade["passed"] else grade["output"][-1200:],
            "out_of_scope": grade["constraints"]["out_of_scope"], "decisions": decisions_of(runner, chat)}


async def run(services, turns: list[tuple], folder: Path, settings: list[str]) -> list[dict]:
    from bench.latency.engine_overhead import apply_settings
    from coding_turn_overhead import offline_model
    from engine.agents.chat.runner import ChatRunner

    apply_settings(services.settings, settings)
    model = PerfectModel()
    offline_model(services, model)
    runner, rows = ChatRunner(services), []
    for task, way in turns:
        try:
            rows.append(await one_task(services, runner, model, task, folder / f"{task.id}-{way}", way))
        except Exception as exc:                        # one broken task must not hide the others
            rows.append({"task": task.key, "way": way, "passed": False, "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps(rows[-1]), flush=True)
    return rows


def line_of(row: dict) -> str:
    if row.get("error"):
        return f"{row['task']:36} {row['way']:10} BROKEN  {row['error'][:120]}"
    signs = [name for name in ("changed", "refused", "red", "extra") if row[name]]
    return (f"{row['task']:36} {row['way']:10} {'pass' if row['passed'] else 'FAILED'}  {row['seconds']:6.1f} s  extra steps {len(row['extra'])}  "
            f"side {row['side']}  {', '.join(signs)}")


def worker(args, turns: list[tuple]) -> None:
    from bench.latency.engine_overhead import isolated_services

    folder = Path(tempfile.mkdtemp(prefix="carlegid_perfect_"))
    try:
        services = isolated_services(folder / "engine")
        asyncio.run(run(services, turns, folder, args.setting))
        services.database.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    sys.stdout.flush()
    os._exit(0)                                         # the engine's daemon threads are not waited for


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--suite", choices=SUITES, default="v2")
    parser.add_argument("--tasks", nargs="*", default=[])
    parser.add_argument("--way", nargs="+", choices=(*WAYS, "all"), default=["edits"],
                        help="; ".join(f"{way}: {text}" for way, text in WAYS.items()))
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--setting", action="append", default=[], metavar="SECTION.KEY=VALUE")
    parser.add_argument("--json", default="")
    parser.add_argument("--worker", nargs="*", default=None, metavar="TASK:WAY", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.way = list(WAYS) if "all" in args.way else args.way
    from coding_bench_tasks import load_tasks, missing_toolchains

    tasks = [t for t in load_tasks(args.suite, args.tasks or None) if not missing_toolchains(t.spec)]
    if args.worker is not None:
        worker(args, [(task, way) for task in tasks for way in WAYS if f"{task.id}:{way}" in args.worker])
    turns = [f"{task.id}:{way}" for task in tasks for way in args.way]
    lanes = [turns[i::args.jobs] for i in range(min(args.jobs, len(turns)))]
    options = [part for setting in args.setting for part in ("--setting", setting)]
    running = [subprocess.Popen([sys.executable, __file__, "--suite", args.suite, *options, "--worker", *lane],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for lane in lanes]
    rows = [json.loads(line) for process in running for line in process.communicate()[0].splitlines()
            if line.startswith('{"task"')]
    rows.sort(key=lambda row: (row["task"], row["way"]))
    print("\n".join(line_of(row) for row in rows))
    print(f"{sum(row['passed'] for row in rows)} of {len(turns)} solved; "
          f"{sum(len(row.get('extra', [])) for row in rows)} extra steps, {sum(row.get('side', 0) for row in rows)} side questions")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return 0 if len(rows) == len(turns) and all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
