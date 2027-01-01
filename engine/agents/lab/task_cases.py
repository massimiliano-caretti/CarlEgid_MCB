"""
LAB-1b, real problems in the lab: the case kind "task". A task case is a coding problem graded by code: a repository
snapshot, the request a user would write, and hidden tests the agent never sees (the coding benchmark's tasks, read
in place, never copied):

  bench/suite_v2/<id>/     32 tasks (v2 format: repo/, hidden/, solution/ the reference, task.yaml)
  bench/suite_micro/<id>/   8 tasks (same format)
  bench/tasks/<id>/         8 tasks (v1 format: repo/, hidden/, task.yaml); their references live apart, in
                            eval/lab/task_references/v1/<id>/ (the bench's folders and fingerprints stay untouched)
  eval/lab/task_pairs/<id>/ 30 tasks, 15 pairs (LRN-R, the second-encounter benchmark; v2 format): <pair>_1 and
                            <pair>_2 work on the same small repository, the second meets the first's pitfall or local
                            convention (task.yaml "pair": id, step, lesson); graded by the hidden tests (the second's
                            include the first's as regression) and by "conventions" (lab_tasks.convention_problems:
                            a path glob and a pattern the project never writes)

A case: {"id": "task-<suite>-<folder>", "kind": "task", "suite", "task", "title", "set", "reference": bool,
"pair": {"id", "step", "lesson"} (pairs only), "conventions": [...] (pairs only),
"content": sha256 of the task's files and its reference (a changed task is a changed case for the pre-registration),
"source": {"request": the task's prompt, "options": {"effort": "normal"}}}.

THE SPLIT, pre-registered before any run (EV-9 sets, case_sets.py): eval/lab/task_split.json lists every case id with
its set and the sha256 digest of that mapping. The rule, fixed with the file: u = the first 12 hex digits of
sha256(SALT + ":" + id) / 16**12; unseen when u < UNSEEN_BELOW, development when u < DEVELOPMENT_BELOW, else
regression (a pair's two tasks hash on the pair, so they share a set); the cases already used to tune the harness are
development whatever u says (CONTAMINATED: the lean-mode
and trial plans' four v2 tasks, and suite_micro, the harness's quick iteration set). A case missing from the file
(added later) gets the same rule; the registered ones never move (check() fails when the file, its digest or the rule
disagree).

UNSEEN means: the lab's tooling never shows its content (title, request, errors: case_sets.redacted in the gate's
report and printout, the A/B verdict, the smoke's printout, the lab's routes) and the release gate, the A/B and the
offline smoke run it like the others. Its files are in the public repository, so this is enforced at the tooling, not
by secrecy: tests/unit/agents/lab/test_task_cases.py fails when a tuning plan (eval/plans/*.yaml task_order) names an
unseen task, when the split changes, or when a printout carries an unseen case's title.

Grading (scripts side: scripts/eval/lab_tasks.py, the coding bench's own grader): the hidden tests pass, the
regression tests too, no protected file changed. A/B (ab.py): every task case runs RUNS = 3 seeded times per arm; an
arm is worse on a case when it passes fewer of the 3.

Pure: files in, cases out; nothing at start-up imports it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from engine.agents.lab import case_sets
from engine.core.settings.config_files import PROJECT_ROOT

KIND_TASK = "task"
RUNS = 3
SPLIT_FORMAT = 1
SALT = "carlegid-lab-1b-2026-12-19"
UNSEEN_BELOW, DEVELOPMENT_BELOW = 0.6, 0.8
SUITES = {"v2": "bench/suite_v2", "micro": "bench/suite_micro", "v1": "bench/tasks", "pairs": "eval/lab/task_pairs"}
PAIRS = "pairs"
REFERENCES_V1 = "eval/lab/task_references/v1"
SPLIT_FILE = "eval/lab/task_split.json"
# Used to tune the harness (eval/plans ca0-1h / ca0-trials4 / ca0-lean3 task_order; suite_micro is the harness's quick
# iteration set): never unseen
CONTAMINATED = frozenset({"task-v2-07_rename_customer_client", "task-v2-10_utcnow_migration",
                          "task-v2-12_failing_test_recurrence", "task-v2-19_js_double_discount"})
IGNORED = ("__pycache__", ".pytest_cache", ".pyc")


def case_id(suite: str, folder: str) -> str:
    return f"task-{suite}-{folder}"


def rule_set(identifier: str) -> str:
    """The pre-registered rule (module docstring)."""
    if identifier in CONTAMINATED or identifier.startswith("task-micro-"):
        return case_sets.DEVELOPMENT
    key = identifier.rsplit("_", 1)[0] if identifier.startswith(f"task-{PAIRS}-") else identifier  # a pair: one draw
    u = int(hashlib.sha256(f"{SALT}:{key}".encode()).hexdigest()[:12], 16) / 16 ** 12
    return case_sets.UNSEEN if u < UNSEEN_BELOW else case_sets.DEVELOPMENT if u < DEVELOPMENT_BELOW \
        else case_sets.REGRESSION


def digest(mapping: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(mapping, sort_keys=True).encode()).hexdigest()


def reference_of(root: Path, suite: str, folder: str) -> Path | None:
    """The reference solution (an overlay of changed files, .deleted = paths removed), None without one."""
    path = root / REFERENCES_V1 / folder if suite == "v1" else root / SUITES[suite] / folder / "solution"
    return path if path.is_dir() else None


def _files(folder: Path | None) -> list[Path]:
    if folder is None:
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and not any(part in IGNORED for part in p.parts)
                  and p.suffix != ".pyc")


def content_hash(task_dir: Path, reference: Path | None) -> str:
    """sha256 of the task's files and its reference (names and bytes)."""
    found = hashlib.sha256()
    for base in (task_dir, reference):
        for path in _files(base):
            found.update(str(path.relative_to(base)).encode() + b"\0" + path.read_bytes() + b"\0")
    return found.hexdigest()[:16]


def discover(root: Path = PROJECT_ROOT) -> list[tuple[str, str, Path]]:
    """(suite, folder, path) of every task folder, in suite then name order."""
    found = []
    for suite, relative in SUITES.items():
        folder = root / relative
        for path in sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []:
            if (path / "task.yaml").is_file():
                found.append((suite, path.name, path))
    return found


def read_split(root: Path = PROJECT_ROOT) -> dict[str, Any]:
    path = root / SPLIT_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def split_record(identifiers: list[str], registered: dict[str, str] | None = None) -> dict[str, Any]:
    """The split file's content for these ids (written before any run of them: lab_tasks.py --write-split). The
    registered ones keep their set: a later write only adds the new cases (LRN-R's pairs on 2026-12-19)."""
    mapping = {i: (registered or {}).get(i) or rule_set(i) for i in sorted({*identifiers, *(registered or {})})}
    return {"format": SPLIT_FORMAT, "rule": {"salt": SALT, "unseen_below": UNSEEN_BELOW,
                                             "development_below": DEVELOPMENT_BELOW,
                                             "contaminated": sorted(CONTAMINATED), "micro": "development"},
            "cases": mapping, "counts": case_sets.counts([{"set": s} for s in mapping.values()]),
            "digest": digest(mapping)}


def check(root: Path = PROJECT_ROOT) -> list[str]:
    """Why the pre-registered split cannot be trusted ([] = it holds)."""
    written = read_split(root)
    mapping = written.get("cases")
    if not isinstance(mapping, dict) or not mapping:
        return [f"{SPLIT_FILE} missing or empty"]
    problems = []
    if digest(mapping) != written.get("digest"):
        problems.append("the split's digest does not match its cases (edited by hand)")
    moved = sorted(i for i, s in mapping.items() if s != rule_set(i))
    if moved:
        problems.append(f"cases not where the rule puts them: {', '.join(moved[:5])}")
    return problems


def load(root: Path = PROJECT_ROOT) -> list[dict[str, Any]]:
    """Every task case (module docstring), its set from the split file (else the rule)."""
    import yaml

    registered = read_split(root).get("cases") or {}
    cases = []
    for suite, folder, path in discover(root):
        spec = yaml.safe_load((path / "task.yaml").read_text(encoding="utf-8")) or {}
        identifier = case_id(suite, folder)
        reference = reference_of(root, suite, folder)
        cases.append({"id": identifier, "kind": KIND_TASK, "suite": suite, "task": folder,
                      "title": str(spec.get("title") or folder), "set": registered.get(identifier)
                      or rule_set(identifier), "reference": reference is not None,
                      "content": content_hash(path, reference),
                      "source": {"request": str(spec.get("prompt") or "").strip(), "options": {"effort": "normal"}},
                      **({"pair": dict(spec["pair"]), "conventions": list(spec.get("conventions") or [])}
                         if isinstance(spec.get("pair"), dict) else {})})
    return cases


def listing(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The gate report's part: how many task cases per set and one row each (an unseen one without its content)."""
    return {"cases": len(cases), "sets": case_sets.counts(cases),
            "with_reference": sum(1 for c in cases if c.get("reference")),
            "rows": [case_sets.redacted({"case_id": c["id"], "suite": c["suite"], "title": c.get("title") or ""},
                                        case_sets.set_of(c)) for c in cases]}
