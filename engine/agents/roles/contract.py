"""
What every role must give back, and the code that checks it (no model judges a role's result).

Every role answers with the hand-off contract (engine/agents/projects/handoff.py): a ```handoff-result``` JSON block
at the end of its answer, read by RoleResult.from_text. Its `artifacts` hold ONE JSON object of the role's kind
(SCHEMAS below, documented in docs/manual/capabilities.md "Callable roles"); finish() checks it:

  plan            planner              {"kind": "plan", "goal", "modules": [{"name", "contract", "files"}],
                                       "tasks": [{"id", "title", "role", "files", "depends_on", "acceptance"}],
                                       "acceptance": [...], "risks": [...]}; ids unique, dependencies known, no cycle,
                                       every task with files and acceptance criteria; plan_order() = run order
  reproduction    bug reproducer       {"kind", "reproduced": bool, "command", "first_result", "regression_test",
                                       "test_failed_before_fix": bool | null, "missing_conditions": [...]}; reproduced
                                       = the command and its first result; not reproduced = the missing conditions
  integration     patch integrator     the code's IntegrationReport (patch_integration.py) plus "explanation": its
                                       status caps the role's ("done" only when the patches integrated and the checks
                                       passed; a question for the user = "blocked")
  test_verdict    tester               {"kind", "verdict": "pass|fail", "command", "tests_run", "failed",
                                       "added_tests": [...]}
  review_verdict  reviewer             {"kind", "verdict": "approve|changes_requested", "findings": [{"severity",
                                       "file", "line", "message"}]}
  frontend_qa     frontend QA          {"kind", "paths": [...], "console_errors": [...], "accessibility": [...],
                                       "layout": [...], "screenshots": {"before", "after"}}; "after" required
  performance     performance analyst  {"kind", "baseline", "candidate", "load", "phases": {"gpu_wait" | "inference" |
                                       "tools" | "tests" | "other": {"baseline_s", "candidate_s", "interval"}},
                                       "verdict", "uncertainty"}; the same load on both, the uncertainty stated
  release_verdict release reviewer     {"kind", "verdict": "go|no_go|conditional", "version", "compatibility",
                                       "migrations", "package", "notes", "rollback", "conditions": [...]}

Tester and reviewer are bound to a snapshot (engine/coding/workspace/work_snapshot.py): their checked_snapshot must
be the id of the tree they checked; finish() compares it with the tree as it is when they end. A "done" with a
problem becomes "unclear" with the problems as blockers: never a "done" the code could not confirm.
"""

from __future__ import annotations

from typing import Any

from engine.agents.projects.handoff import RESULT_FENCE, RoleResult

SCHEMAS: dict[str, str] = {
    "plan": '{"kind": "plan", "goal": "...", "modules": [{"name": "...", "contract": "...", "files": ["..."]}], '
            '"tasks": [{"id": "t1", "title": "...", "role": "planner|tester|...|implementer", "files": ["..."], '
            '"depends_on": [], "acceptance": ["..."]}], "acceptance": ["..."], "risks": ["..."]}',
    "reproduction": '{"kind": "reproduction", "reproduced": true, "command": "...", "first_result": "...", '
                    '"regression_test": "path::name or \\"\\"", "test_failed_before_fix": true, '
                    '"missing_conditions": []}',
    "integration": '{"kind": "integration", "status": "integrated|refused|conflict|checks_failed|ask_user", '
                   '"explanation": "..."}',
    "test_verdict": '{"kind": "test_verdict", "verdict": "pass|fail", "command": "...", "tests_run": 0, '
                    '"failed": 0, "added_tests": ["..."]}',
    "review_verdict": '{"kind": "review_verdict", "verdict": "approve|changes_requested", '
                      '"findings": [{"severity": "high|medium|low", "file": "...", "line": 0, "message": "..."}]}',
    "frontend_qa": '{"kind": "frontend_qa", "paths": ["..."], "console_errors": [], "accessibility": [], '
                   '"layout": [], "screenshots": {"before": "...", "after": "..."}}',
    "performance": '{"kind": "performance", "baseline": "...", "candidate": "...", "load": "...", "phases": '
                   '{"gpu_wait": {"baseline_s": 0, "candidate_s": 0, "interval": [0, 0]}, "inference": {}, '
                   '"tools": {}, "tests": {}}, "verdict": "...", "uncertainty": "..."}',
    "release_verdict": '{"kind": "release_verdict", "verdict": "go|no_go|conditional", "version": "...", '
                       '"compatibility": "...", "migrations": "...", "package": "...", "notes": "...", '
                       '"rollback": "...", "conditions": []}',
}
PERFORMANCE_PHASES = ("gpu_wait", "inference", "tools", "tests", "other")
RELEASE_AREAS = ("compatibility", "migrations", "package", "notes", "rollback")


def contract_text(artefact: str, binds_snapshot: bool) -> str:
    """The hand-off contract added after a role's prompt (registry.load_role)."""
    lines = ["## Hand-off contract",
             "The first message may be a task brief (goal, start commit, files you may change, tools, budget, "
             "\"Done when\" criteria, facts established by code): work only inside it.",
             f"End your answer with a ```{RESULT_FENCE}``` block holding JSON: {{\"status\": \"done|blocked|failed\", "
             "\"summary\": \"...\", \"diff\": \"...\", \"artifacts\": [<your artefact>], \"evidence\": [{\"kind\": "
             "\"command|test|screenshot|note\", \"text\": \"...\"}], \"blockers\": [...], \"checked_snapshot\": "
             "\"...\"}.",
             f"Your artefact (a JSON object inside artifacts): {SCHEMAS[artefact]}",
             "\"done\" only with evidence (the commands you ran and what they printed); what you could not do goes "
             "in blockers, a question for the user makes the status \"blocked\". Code checks the block: a \"done\" "
             "it cannot confirm is not accepted."]
    if binds_snapshot:
        lines.append("Your verdict is bound to the snapshot you checked: copy into checked_snapshot the \"Snapshot "
                     "now\" id of the facts, and do not change files after your last check.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The checks of each artefact
# --------------------------------------------------------------------------- #

def _texts(value: Any) -> list[str]:
    return [str(item) for item in value if str(item).strip()] if isinstance(value, list) else []


def plan_order(plan: dict) -> list[str]:
    """The task ids in an order that respects depends_on (stable: the plan's order among the ready ones);
    ValueError on an unknown dependency or a cycle."""
    tasks = [task for task in plan.get("tasks") or [] if isinstance(task, dict)]
    ids = [str(task.get("id") or "") for task in tasks]
    needs = {str(task.get("id") or ""): _texts(task.get("depends_on")) for task in tasks}
    for task_id, deps in needs.items():
        unknown = [dep for dep in deps if dep not in needs]
        if unknown:
            raise ValueError(f"task {task_id} depends on unknown {', '.join(unknown)}")
    order: list[str] = []
    while len(order) < len(ids):
        ready = [task_id for task_id in ids if task_id not in order and all(dep in order for dep in needs[task_id])]
        if not ready:
            raise ValueError("the dependencies have a cycle: " + ", ".join(i for i in ids if i not in order))
        order.append(ready[0])
    return order


def _plan(art: dict) -> list[str]:
    problems = []
    tasks = [task for task in art.get("tasks") or [] if isinstance(task, dict)]
    if not tasks:
        return ["the plan has no tasks"]
    ids = [str(task.get("id") or "").strip() for task in tasks]
    if "" in ids or len(set(ids)) != len(ids):
        problems.append("every task needs its own id")
    for task in tasks:
        if not _texts(task.get("files")):
            problems.append(f"task {task.get('id')} lists no files")
        if not _texts(task.get("acceptance")):
            problems.append(f"task {task.get('id')} has no acceptance criteria")
    if not problems:
        try:
            plan_order(art)
        except ValueError as exc:
            problems.append(str(exc))
    return problems


def _reproduction(art: dict) -> list[str]:
    if art.get("reproduced") is True:
        missing = [key for key in ("command", "first_result") if not str(art.get(key) or "").strip()]
        return [f"a reproduction needs its {key}" for key in missing]
    if art.get("reproduced") is False:
        return [] if _texts(art.get("missing_conditions")) else ["not reproduced: name the missing conditions"]
    return ["say whether the bug reproduced (reproduced: true or false)"]


def _verdict(allowed: tuple[str, ...]):
    def check(art: dict) -> list[str]:
        return [] if art.get("verdict") in allowed else [f"verdict must be one of {', '.join(allowed)}"]
    return check


def _frontend(art: dict) -> list[str]:
    shots = art.get("screenshots") if isinstance(art.get("screenshots"), dict) else {}
    problems = [] if str(shots.get("after") or "").strip() else ["attach the screenshot after the change"]
    if not _texts(art.get("paths")):
        problems.append("list the browser paths checked")
    return problems


def _performance(art: dict) -> list[str]:
    problems = [f"name the {key}" for key in ("baseline", "candidate", "load") if not str(art.get(key) or "").strip()]
    if not str(art.get("uncertainty") or "").strip():
        problems.append("state the uncertainty")
    phases = art.get("phases") if isinstance(art.get("phases"), dict) else {}
    if not any(name in phases for name in PERFORMANCE_PHASES):
        problems.append("split the time into " + ", ".join(PERFORMANCE_PHASES))
    return problems


def _release(art: dict) -> list[str]:
    problems = _verdict(("go", "no_go", "conditional"))(art)
    problems += [f"say something about {area}" for area in RELEASE_AREAS if not str(art.get(area) or "").strip()]
    if art.get("verdict") == "conditional" and not _texts(art.get("conditions")):
        problems.append("a conditional verdict lists its conditions")
    return problems


CHECKS = {"plan": _plan, "reproduction": _reproduction, "integration": lambda art: [],
          "test_verdict": _verdict(("pass", "fail")), "review_verdict": _verdict(("approve", "changes_requested")),
          "frontend_qa": _frontend, "performance": _performance, "release_verdict": _release}


def validate(artefact: str, result: RoleResult) -> list[str]:
    """The problems of a result's artefact ([] = it is complete)."""
    art = result.artifact_json(artefact)
    if art is None:
        return [f"no {artefact} artefact (a JSON object with \"kind\": \"{artefact}\" in artifacts)"]
    return CHECKS[artefact](art)


def finish(role: Any, result: RoleResult, snapshot_now: str | None = None, integration: Any = None) -> RoleResult:
    """
    The result as the coordinator may trust it: the artefact checked, the snapshot binding checked (tester,
    reviewer), the integrator's status capped by the code's report. A "done" with a problem becomes "unclear".
    """
    problems = validate(role.artefact, result)
    if role.binds_snapshot:
        if not result.checked_snapshot.strip():
            problems.append("no checked_snapshot: the verdict is not bound to a snapshot")
        elif snapshot_now and result.checked_snapshot.strip() != snapshot_now:
            problems.append(f"the verdict is about {result.checked_snapshot.strip()}, the tree is now {snapshot_now}")
    if integration is not None:
        if integration.questions and result.status == "done":
            result.status = "blocked"
        result.blockers += [q for q in integration.questions if q not in result.blockers]
        if not integration.ok:
            problems.append(f"the integration ended {integration.status}")
        result.checked_snapshot = result.checked_snapshot or integration.snapshot_after
    if problems and result.status == "done":
        result.status = "unclear"
    if problems:
        result.blockers += [f"check: {problem}" for problem in problems]
    return result
