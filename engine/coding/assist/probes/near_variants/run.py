"""
One near-variant check: changed functions with examples -> one sandboxed run of the probe script -> observations.

    report = await check(context, root, changes, request_text)      # changes: [(path, original text | None)]
    report.observations                                             # at most MAX_OBSERVATIONS, the strongest first
    report.note()                                                   # "" when nothing stands out

A target is a module function, static or class method of a changed file that changed itself or calls (in the same file)
something that did: a fix often goes into a helper the tests never call. The rules of the runtime probes decide what
may run (probes/runner/selection.py: no side effect in the function or in the changed code it reaches, no module that
works at import); the parameters' types do not matter here, the values come from the examples. Isolated sandbox only,
project read-only, no network, BUDGET_S for all the calls.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.near_variants import judge, letters, neighbours
from engine.coding.assist.probes.near_variants.examples import UNKNOWN, Example, from_request, from_tests
from engine.coding.assist.probes.near_variants.values import Unsupported, evaluate, to_spec
from engine.coding.assist.probes.runner import selection

logger = logging.getLogger(__name__)

BUDGET_S = 5.0
CALL_TIMEOUT_S = 0.5
START_S = 6.0                            # interpreter, imports and the sandbox, beyond BUDGET_S
MAX_TARGETS = 4
MAX_TEST_FILES = 12
SEARCH_S = 1.0                           # reading them
MAX_FILE_BYTES = 200_000
MAX_EXAMPLES = 8                         # run per function
MAX_SIZED = 4                            # of them with size variants
MAX_LETTER_PLANS = 3
MAX_OBSERVATIONS = 3
REPR_CHARS = 1500
SCRIPT = Path(__file__).resolve().parent / "variant_script.py"

HEAD = ("Inputs close to the examples of the request and of the tests, run on your code. These are facts, not "
        "verdicts:")
TAIL = ("Is the example fixed and not the whole class? If the request covers these inputs, handle the general case, not "
        "one more value. If they are out of its scope, leave the code as it is and say so in one line.")


@dataclass
class Target:
    probe: selection.ProbeTarget
    texts: str                           # docstrings of the function and of the code of the file it reaches
    own: bool                            # its own text changed, not only what it calls
    examples: list[Example] = field(default_factory=list)


@dataclass
class Case:
    example: int
    kind: str                            # "example", "swap", or a kind of neighbours.py
    call: Example
    place: str = ""                      # swap: what stands in the letter's place
    plan: int = -1                       # swap: index of the letter plan


@dataclass
class Report:
    observations: list[judge.Observation] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)       # that ran
    examples: int = 0
    calls: int = 0
    not_run: str = ""

    def note(self) -> str:
        if not self.observations:
            return ""
        return "\n".join([HEAD, *(f"- {o.text}" for o in self.observations), TAIL])


# --------------------------------------------------------------------------- #
# Targets and examples
# --------------------------------------------------------------------------- #

def _calls(node: ast.AST) -> set[str]:
    return {selection._dotted(n.func).removeprefix("self.").removeprefix("cls.") for n in ast.walk(node)
            if isinstance(n, ast.Call)} | {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _constants_changed(old_text: str | None, tree: ast.Module) -> set[str]:
    """Module names whose value changed (a table or a pattern the functions read)."""
    def assigned(module: ast.Module) -> dict[str, str]:
        found = {}
        for node in module.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) \
                else []
            found.update({t.id: ast.dump(node) for t in targets if isinstance(t, ast.Name)})
        return found
    try:
        before = assigned(ast.parse(old_text)) if old_text is not None else {}
    except (SyntaxError, ValueError):
        return set()
    return {name for name, dump in assigned(tree).items() if before.get(name) != dump}


def targets_of(root: Path, changes: list[tuple[Path, str | None]]) -> list[Target]:
    from engine.coding.verification.impact import is_test_file
    found: list[Target] = []
    for path, old_text in changes:
        file = Path(path).resolve()
        if file.suffix != ".py" or not file.is_file() or not file.is_relative_to(root):
            continue
        rel = file.relative_to(root).as_posix()
        if is_test_file(rel):
            continue
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text)
            rows = selection.changed_functions(old_text, text)
        except (OSError, SyntaxError, ValueError):
            continue
        runs_code = selection.module_runs_code(tree)
        nodes = {row[0]: row[1] for row in rows}
        changed = {row[0] for row in rows if row[5]}
        constants = _constants_changed(old_text, tree)
        reads = {name: _calls(node) for name, node in nodes.items()}
        for qualname, node, kind, reason, before, own in rows:
            reached, waiting = {qualname}, [qualname]
            while waiting:
                for name in reads[waiting.pop()] & set(nodes) - reached:
                    reached.add(name)
                    waiting.append(name)
            touched = reached & changed
            if not touched and not any(reads[name] & constants for name in reached):
                continue
            if reason or selection._skip_reason(qualname, node, kind, runs_code, False) \
                    or any(selection.side_effect(nodes[name]) for name in reached):
                continue
            signature = inputs.signature_from_ast(node, bound_first=kind == selection.CLASS)
            docs = "\n".join(ast.get_docstring(nodes[name]) or "" for name in sorted(reached))
            found.append(Target(selection.ProbeTarget(file, rel, qualname, kind, node, signature, old_text, before,
                                                      selection.module_name(root, file)), docs, own))
    return found


def _near_test_files(root: Path, changed: list[str]) -> list[str]:
    """The Python files of the folders `tests` / `test` beside or above the changed files."""
    folders = {parent / name for rel in changed for parent in [root / rel, *(root / rel).parents]
               if parent.is_relative_to(root) for name in ("tests", "test")}
    return [path.relative_to(root).as_posix() for folder in sorted(folders) if folder.is_dir()
            for path in sorted(folder.rglob("*.py"))]


def _tests(root: Path, changes: list[tuple[Path, str | None]], functions: set[str]) -> list[tuple[str, str]]:
    """(relative path, text) of the test files that call a target: those of this turn first, then those named after a
    changed file. The whole project is walked only when the test folders near the change hold no call. impact.
    select_tests is not used: on a large project with nothing in its caches it took 100 s, and this only finds calls."""
    from engine.coding.verification.impact import _project_files, is_test_file
    changed = [Path(path).resolve().relative_to(root).as_posix() for path, _old in changes
               if Path(path).resolve().is_relative_to(root)]
    stems = [Path(rel).stem for rel in changed]
    called = re.compile(r"\b(?:" + "|".join(re.escape(name.rsplit(".", 1)[-1]) for name in sorted(functions)) + r")\s*\(")
    found: list[tuple[str, str]] = []
    for files in (lambda: [*changed, *_near_test_files(root, changed)], lambda: _project_files(root, {".py"})):
        names = [rel for rel in dict.fromkeys(files()) if rel.endswith(".py") and is_test_file(rel)]
        names.sort(key=lambda rel: (rel not in changed, not any(stem in Path(rel).stem for stem in stems)))
        started = time.monotonic()
        for rel in names:
            if len(found) >= MAX_TEST_FILES or time.monotonic() - started > SEARCH_S:
                break
            try:
                if (root / rel).stat().st_size <= MAX_FILE_BYTES:
                    text = (root / rel).read_text(encoding="utf-8", errors="replace")
                    if called.search(text):
                        found.append((rel, text))
            except OSError:
                continue
        if found:
            break
    return found


def _richness(example: Example, request: str) -> tuple:
    """The request's examples first, then the tests it names, then those with letters of a class; the rest as found."""
    values = [*example.args, *example.kwargs.values()]
    return (example.source != "request", not (example.test and example.test in request),
            not any(letters.kind_of(c) for value in values for text in letters.texts_in(value) for c in text))


def prepare(root: Path, changes: list[tuple[Path, str | None]], request: str) -> tuple[list[Target], set[str]]:
    """The targets with their examples, and the labels of every call a test already makes (never reported)."""
    targets = targets_of(root, changes)
    if not targets:
        return [], set()
    modules: dict[str, str] = {}
    for target in targets:
        modules.setdefault(target.probe.qualname, target.probe.module or Path(target.probe.rel).stem)
    takes_one = {t.probe.qualname: t.own and len([p for p in t.probe.signature.params if not p.has_default]) == 1
                 for t in targets}
    found = from_request(modules, request, takes_one) + from_tests(modules, _tests(root, changes, set(modules)))
    known = {example.label for example in found}
    for target in targets:
        mine = {e.label: e for e in reversed(found) if e.function == target.probe.qualname and not e.raises
                and modules[e.function] == (target.probe.module or Path(target.probe.rel).stem)}
        ordered = sorted(reversed(list(mine.values())), key=lambda e: _richness(e, request))
        target.examples = ordered[:MAX_EXAMPLES]
    chosen = [t for t in targets if t.examples]
    chosen.sort(key=lambda t: not t.own)
    return chosen[:MAX_TARGETS], known


# --------------------------------------------------------------------------- #
# Calls
# --------------------------------------------------------------------------- #

def cases_of(target: Target, known: set[str], request: str) -> tuple[list[Case], list[list[letters.LetterPlan]]]:
    """The calls of one target, the examples first; and the letter plans of each example."""
    cases = [Case(i, "example", example) for i, example in enumerate(target.examples)]
    texts = [text for e in target.examples for v in [*e.args, *e.kwargs.values()] for text in letters.texts_in(v)]
    covered = {form for text in texts for c in text for form in (c, c.lower(), c.upper())}
    plans: list[list[letters.LetterPlan]] = [[] for _ in target.examples]
    readable = [i for i, example in enumerate(target.examples) if "…" not in example.label]
    if not letters.restricted(request, target.texts):
        used: list[str] = []
        for i, example in enumerate(target.examples):
            if i not in readable:                         # cut in the note: the letter that changed would not be seen
                continue
            for plan in letters.plans([*example.args, *example.kwargs.values()], covered):
                if used.count(plan.kind) < 2 and len(used) < 2 * MAX_LETTER_PLANS:
                    used.append(plan.kind)
                    plans[i].append(plan)
    for i, example in enumerate(target.examples):
        for number, plan in enumerate(plans[i]):
            for place in plan.needed():
                call = Example(example.function, [letters.swap(v, plan.letter, place) for v in example.args],
                               {k: letters.swap(v, plan.letter, place) for k, v in example.kwargs.items()})
                cases.append(Case(i, "swap", call, place, number))
    seen = set(known)
    for i in readable[:MAX_SIZED]:
        example = target.examples[i]
        for variant in neighbours.variants(example.args, example.kwargs):
            call = Example(example.function, variant.args, variant.kwargs)
            if call.label not in seen:
                seen.add(call.label)
                cases.append(Case(i, variant.kind, call))
    return cases, plans


def _entry(target: Target, cases: list[Case], folder: Path) -> dict:
    probe = target.probe
    entry = {"id": probe.id, "file": str(probe.file), "module": probe.module, "qualname": probe.qualname,
             "kind": probe.kind, "old_file": None, "complexity": None, "modes": ["edge"],
             "cases": [{"args": [to_spec(v) for v in case.call.args],
                        "kwargs": {k: to_spec(v) for k, v in case.call.kwargs.items()}} for case in cases]}
    if probe.differential:
        old_file = folder / "previous" / probe.rel
        old_file.parent.mkdir(parents=True, exist_ok=True)
        old_file.write_text(probe.old_text or "", encoding="utf-8")
        entry.update(old_file=str(old_file), modes=["edge", "differential"])
    return entry


def _met(example: Example, outcome: dict | None) -> bool | None:
    """The code gives the stated result (None: not stated, or not comparable)."""
    if not outcome or outcome.get("s") != "ret":
        return False
    if example.expected is UNKNOWN:
        return None
    text = (outcome.get("r") or "").replace("datetime.", "")
    if text == repr(example.expected).replace("datetime.", ""):
        return True
    try:
        return bool(evaluate(ast.parse(text, mode="eval").body) == example.expected)
    except (SyntaxError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Observations
# --------------------------------------------------------------------------- #

def _letter_text(target: Target, example: Example, plan: letters.LetterPlan, finding: letters.LetterFinding,
                 results: dict[str, dict]) -> str:
    first = finding.letters[0]
    call = Example(example.function, [letters.swap(v, plan.letter, first) for v in example.args],
                   {k: letters.swap(v, plan.letter, first) for k, v in example.kwargs.items()})
    what = {letters.LOST: f"{first!r} is lost, as if it were not there", letters.KEPT: f"{first!r} stays as it is",
            letters.REFUSED: f"{first!r} is refused",
            "": f"with {letters.plain(first)!r} the result is another one, while {plan.letter!r} counts as "
                f"{letters.plain(plan.letter)!r}"}
    rest = " ".join(finding.letters[1:])
    return (f"{example.label} {judge.shown(results[plan.letter])}, but {call.label} {judge.shown(results[first])}: "
            f"{what[finding.fate]}." + (f" The same for: {rest}." if rest else ""))


def _variant_text(relation: str, example: Example, case: Case, base: dict, entry: dict) -> str:
    now = f"{case.call.label} {judge.shown(entry['new'])}"
    if relation == judge.SAME_FAULT:
        return (f"{example.label} {judge.shown(base['old'], 'gave')} before this turn and is fixed now, but {now}: the "
                "same failure.")
    if relation == judge.NEW_FAULT:
        return f"{now}; before this turn it {judge.shown(entry['old'], 'gave')}."
    return f"{example.label} gives a value, but {now}: the function ends there with no return."


def observe(target: Target, cases: list[Case], plans: list[list[letters.LetterPlan]],
            entries: dict[int, dict]) -> list[judge.Observation]:
    """The observations of one target: at most one per relation and kind of letter."""
    results = {number: entries.get(number) for number in range(len(cases))}
    base = {case.example: results[n] for n, case in enumerate(cases) if case.kind == "example"}
    usable = set()
    for i, example in enumerate(target.examples):
        entry = base.get(i)
        if entry and judge.stable(entry):
            met = _met(example, entry["new"])
            if met or (met is None and entry.get("old")):        # a stated result not met: the tests' job, not ours
                usable.add(i)
    found: dict[tuple[str, str], judge.Observation] = {}
    for i in sorted(usable):
        for number, plan in enumerate(plans[i]):
            rows = {c.place: results[n] for n, c in enumerate(cases)
                    if c.kind == "swap" and c.example == i and c.plan == number and judge.stable(results[n])}
            rows[plan.letter] = base[i]
            new = {place: entry["new"] for place, entry in rows.items() if entry}
            old = {place: entry["old"] for place, entry in rows.items() if entry and entry.get("old")}
            finding = letters.judge(plan, new.get, old.get if old else None)
            if finding is not None and (judge.LETTERS, plan.kind) not in found:
                found[(judge.LETTERS, plan.kind)] = judge.Observation(
                    judge.LETTERS, target.probe.id, _letter_text(target, target.examples[i], plan, finding, new))
    falls_off = judge.falls_off_the_end(target.probe.node)
    for n, case in enumerate(cases):
        entry = results[n]
        if case.kind in ("example", "swap") or case.example not in usable or not judge.stable(entry):
            continue
        relation = judge.compare(case.kind, base[case.example], entry, falls_off=falls_off)
        if relation and (relation, "") not in found:
            found[(relation, "")] = judge.Observation(relation, target.probe.id, _variant_text(
                relation, target.examples[case.example], case, base[case.example], entry))
    return list(found.values())


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

async def check(context: Any, root: Path, changes: list[tuple[Path, str | None]], request: str, *,
                budget_s: float = BUDGET_S, executor: selection.Executor | None = None, work_dir: Path | None = None,
                python: str | None = None) -> Report:
    """Never raises (not_run says why nothing ran). executor: tests run the script without the sandbox."""
    try:
        return await _check(context, Path(root).resolve(), list(changes), request, budget_s, executor, work_dir, python)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: never breaks the turn
        logger.warning("Near-variant check failed: %s", exc, exc_info=True)
        return Report(not_run=f"internal error: {type(exc).__name__}: {exc}")


async def _check(context, root, changes, request, budget_s, executor, work_dir, python) -> Report:
    from engine.coding.assist.probes.report import ProbeReport
    from engine.coding.assist.probes.runner import PROBE_SCRIPT, sandbox_executor
    from engine.coding.assist.probes.runner.entry_points import _python
    from engine.coding.assist.probes.runner.execution import _environment, _job_folder

    targets, known = await asyncio.to_thread(prepare, root, changes, request)
    if not targets:
        return Report(not_run="no changed function with an example")
    if executor is None:
        from engine.coding.assist.api_cards import sandbox_isolated
        if context is None or not await asyncio.to_thread(sandbox_isolated, context):
            return Report(not_run="no isolated sandbox: the project's code is not run")
    folder = Path(work_dir) if work_dir else _job_folder(context)
    folder.mkdir(parents=True, exist_ok=True)
    work, entries = [], []
    for target in targets:
        cases, plans = cases_of(target, known, request)
        try:
            entries.append(_entry(target, cases, folder))
        except Unsupported:
            continue
        work.append((target, cases, plans))
    config = {"root": str(root), "output": str(folder / "result.json"), "max_seconds": budget_s,
              "per_call_timeout_s": CALL_TIMEOUT_S, "repr_chars": REPR_CHARS, "targets": entries}
    shutil.copyfile(PROBE_SCRIPT, folder / "probe_script.py")
    shutil.copyfile(SCRIPT, folder / SCRIPT.name)
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    executor = executor or sandbox_executor(context, folder, root, ProbeReport())
    code, _output = await executor([_python(context, root, python), str(folder / SCRIPT.name),
                                    str(folder / "config.json")], root, budget_s + START_S, _environment(root))
    try:
        data = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Report(not_run=f"the probe process wrote no result (exit code {code})")
    results = {entry.get("id"): entry for entry in data.get("targets") or []}
    report = Report()
    for target, cases, plans in work:
        entry = results.get(target.probe.id) or {}
        ran = {row["i"]: row for row in entry.get("cases") or [] if isinstance(row.get("i"), int)}
        if ran:
            report.functions.append(target.probe.id)
            report.examples += len(target.examples)
            report.calls += len(ran)
            report.observations += observe(target, cases, plans, ran)
    report.observations.sort(key=lambda o: judge.ORDER.index(o.kind))
    report.observations = report.observations[:MAX_OBSERVATIONS]
    return report


__all__ = ["BUDGET_S", "Report", "START_S", "check", "prepare", "targets_of"]
