"""
The integrity of a project's change from the first worker to the user's folder: what a task inherits is what its own
changes are measured against, every composition uses the plan's real order, work built on an earlier version of
another task's work is never combined silently, a file that could not be carried is named, and the outcome is about
the version the user has.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.projects import actions, checks, integration, outcome, plan, runtime, workers
from engine.agents.projects.model import BLOCKED, DONE
from engine.agents.projects.store import ProjectStore
from engine.coding.workspace.worktrees import FileChange, text_hash
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401
from tests.unit.agents.projects.test_workers import DONE_BLOCK


def git(root, *args):
    import subprocess

    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


@pytest.fixture()
def team(services, tmp_path, monkeypatch):
    """A git project whose sub-agents are the functions of `work`: {task title: fn(root)}."""
    from engine.agents.delegation.outcome import SpecialistOutcome

    root = tmp_path / "code"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    work: dict = {}

    async def fake_outcome(agent, task, context, isolation=None, accept=False):
        for title, function in work.items():
            if title in task.split("(Project goal")[0]:
                function(isolation.project_root)
        return SpecialistOutcome(agent, DONE_BLOCK, run_id="r1")

    async def no_wait(services, model_name, run_id=""):
        return 0.0

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", fake_outcome)
    monkeypatch.setattr("engine.agents.delegation.background.wait_for_model", no_wait)
    store = ProjectStore(services.database)

    def run(steps, functions, project=None):
        work.clear()
        work.update(functions)
        project = project or actions.create(services, None, {"goal": "G", "folder": str(root), "plan": steps})
        executor = workers.executor_for(services, project)

        async def go():
            return await runtime.coordinator_for(services, store, store.load(project.id), executor,
                                                 known=lambda name: False).run()
        return asyncio.run(go()), {task.id: task for task in store.tasks(project.id)}
    return store, root, run


def writes(name, text):
    def function(root):
        (root / name).write_text(text)
    return function


def appends(name, text):
    def function(root):
        (root / name).write_text((root / name).read_text() + text)
    return function


def patch_of(services, project):
    record = integration.record_of(services, project)
    return {change.path: change for change in record.attempt(integration.INTEGRATED).file_changes()}


def step(task_id, title, *needs, role="implementer", files=()):
    return {"id": task_id, "title": title, "role": role, "needs": list(needs), "files": list(files)}


def test_a_file_an_earlier_task_created_keeps_the_later_tasks_changes(services, team):
    _, root, run = team
    finished, tasks = run([step("a", "Create it"), step("b", "Extend it", "a")],
                          {"Create it": writes("new.py", "a = 1\n"), "Extend it": appends("new.py", "b = 2\n")})
    assert [task.status for task in tasks.values()] == [DONE, DONE], [task.note for task in tasks.values()]
    assert patch_of(services, finished)["new.py"].after == "a = 1\nb = 2\n"
    change = integration.task_changes(services, finished, tasks["b"])[0]
    assert change.before == "a = 1\n", "the task's own change is measured against what it started from"
    assert actions.apply(services, ProjectStore(services.database), finished, unverified=True) == ["new.py"]
    assert (root / "new.py").read_text() == "a = 1\nb = 2\n"


def test_an_inherited_change_of_a_base_file_is_not_the_later_tasks(services, team):
    _, _, run = team
    finished, tasks = run([step("a", "First edit"), step("b", "Second edit", "a")],
                          {"First edit": writes("app.py", "x = 2\n"), "Second edit": appends("app.py", "y = 3\n")})
    change = integration.task_changes(services, finished, tasks["b"])[0]
    assert (change.before, change.after) == ("x = 2\n", "x = 2\ny = 3\n")
    whole = patch_of(services, finished)["app.py"]
    assert (whole.before, whole.after) == ("x = 1\n", "x = 2\ny = 3\n")


def test_every_worker_sees_the_plans_order_whatever_the_order_it_was_written_in(services, team):
    _, _, run = team
    seen = {}
    finished, tasks = run(
        [step("extend", "Extend it", "create"), step("create", "Create it"), step("last", "Look at it", "extend")],
        {"Create it": writes("new.py", "a = 1\n"), "Extend it": appends("new.py", "b = 2\n"),
         "Look at it": lambda root: (seen.update(text=(root / "new.py").read_text()),
                                     (root / "note.md").write_text("ok\n"))})
    assert all(task.status == DONE for task in tasks.values()), [task.note for task in tasks.values()]
    assert seen["text"] == patch_of(services, finished)["new.py"].after == "a = 1\nb = 2\n"


def test_a_task_never_starts_on_two_works_that_conflict(services, team):
    store, _, run = team
    started = []
    finished, tasks = run(
        [step("a", "Left side"), step("b", "Right side"), step("c", "Join them", "a", "b")],
        {"Left side": writes("app.py", "x = 'left'\n"), "Right side": writes("app.py", "x = 'right'\n"),
         "Join them": lambda root: started.append(1)})
    assert not started and tasks["c"].status == BLOCKED and "app.py" in tasks["c"].note
    assert finished.integration["clashes"] == [{"path": "app.py", "earlier": "a", "later": "b"}]
    actions.rebase(services, store, store.load(finished.id), "b")
    again, tasks = run(None, {"Right side": appends("app.py", "y = 'right'\n"),
                              "Join them": appends("app.py", "z = 'both'\n")}, project=store.load(finished.id))
    assert all(task.status == DONE for task in tasks.values()), [task.note for task in tasks.values()]
    assert patch_of(services, again)["app.py"].after == "x = 'left'\ny = 'right'\nz = 'both'\n"


def test_work_built_on_an_earlier_version_never_overwrites_the_new_one(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests(), plan=[
        {"id": "a", "title": "A", "role": "implementer"}, {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}])
    tasks = {task.id: task for task in store.tasks(project.id)}
    old, new = "one\n", "one, done again\n"
    integration.save_changes(services, project, tasks["a"], [FileChange("n.py", None, new, "")])
    integration.save_changes(services, project, tasks["b"], [FileChange("n.py", old, old + "b\n", text_hash(old))])
    state = actions.prepare(services, store, project)
    assert state["status"] == integration.CONFLICT and "earlier version" in state["conflicts"][0]
    assert state["clashes"] == [{"path": "n.py", "earlier": "a", "later": "b"}], "it can be rebased"
    integration.save_changes(services, project, tasks["b"], [FileChange("n.py", new, new + "b\n", text_hash(new))])
    assert actions.prepare(services, store, project)["status"] == integration.READY


def test_a_file_that_cannot_be_carried_is_named(services, team):
    _, _, run = team

    def picture(root):
        (root / "logo.png").write_bytes(b"\x89PNG\0\0\1\2")
        (root / "page.html").write_text("<img src=logo.png>\n")
    finished, tasks = run([step("a", "Draw it")], {"Draw it": picture})
    assert finished.integration["left_out"] == {"a": ["logo.png"]}
    assert any("logo.png" in item["text"] for item in tasks["a"].result["evidence"])
    assert any("logo.png" in line for line in outcome.of(finished, list(tasks.values()))["evidence"])


def test_the_identity_of_a_patch_sees_what_its_preview_does_not():
    def one(before, after, path="a.txt"):
        return checks.patch_id([FileChange(path, before, after, text_hash(before))])
    long = "".join(f"{n}\n" for n in range(4000))
    different = [one("x", "x\n"), one("x", "y"), one(None, ""), one("", None), one(None, "", "b.txt"),
                 one(None, long), one(None, long + "end\n"), one("a\n", "a\r\n")]
    assert len(set(different)) == len(different) and all(different)
    assert checks.patch_id([]) == "" and one("x", "y") == one("x", "y")


def test_the_checks_of_a_previous_version_hold_for_the_same_files_only(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests())
    project.integration["checks"]["patch"] = "0123456789abcdef"          # the identity a previous version kept
    assert actions.prepare(services, store, project)["checks"]["state"] == checks.VERIFIED
    tasks = store.tasks(project.id)
    integration.save_changes(services, project, tasks[1], [FileChange("test_calc.py", None, "other\n", "")])
    assert actions.prepare(services, store, project)["checks"]["stale"] is True


def test_an_empty_new_file_is_part_of_the_whole_patch_and_can_be_chosen(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests(), plan=[
        {"id": "a", "title": "A", "role": "implementer"}, {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}])
    tasks = store.tasks(project.id)
    integration.save_changes(services, project, tasks[1], [FileChange("pkg/__init__.py", None, "", ""),
                                                          FileChange("test_calc.py", None, "add(1, 1) == 2\n", "")])
    actions.prepare(services, store, project)
    rows = {row["path"]: [hunk["id"] for hunk in row["hunks"]] for row in integration.hunks(services, project)}
    assert len(rows["pkg/__init__.py"]) == 1, "nothing to choose: an empty file was lost in silence"
    written = actions.apply(services, store, project, unverified=True, hunk_ids=rows)
    assert "pkg/__init__.py" in written and (folder / "pkg" / "__init__.py").read_text() == ""
    assert project.integration["partial"] == {}


def test_the_outcome_is_about_the_part_that_was_applied(services, folder):  # noqa: F811
    from engine.agents.projects import views

    store, project = run_project(services, folder, Writer(reproduce=True), FakeTests())
    assert outcome.of(project, store.tasks(project.id))["level"] == outcome.REPRODUCED_FIXED
    ids = {row["path"]: [hunk["id"] for hunk in row["hunks"]] for row in integration.hunks(services, project)}
    actions.apply(services, store, project, unverified=True, hunk_ids={"calc.py": ids["calc.py"]})
    found = outcome.of(project, store.tasks(project.id))
    assert found["level"] == outcome.CHECKS_MISSING and "1 of 2 hunks" in found["why"]
    actions.undo(services, store, project)
    assert outcome.of(project, store.tasks(project.id))["level"] == outcome.REPRODUCED_FIXED
    actions.apply(services, store, project)
    (folder / "calc.py").write_text("edited by hand\n")
    view = views.project_view(store, store.load(project.id))
    assert view["outcome"]["level"] == outcome.CHECKS_MISSING, "the files are no longer the ones the checks ran on"


def test_an_approval_of_an_earlier_version_is_not_shown_as_one_of_this(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests())
    tasks = store.tasks(project.id)
    reviewer = tasks[1]
    reviewer.role = "reviewer"

    def shown(reviewed):
        reviewer.result = {"status": "done", "evidence": [{"kind": "note", "text": "x"}], "reviewed": reviewed}
        return " ".join(outcome.of(project, tasks)["evidence"])
    assert "a reviewer approved the change" in shown(project.integration["patch"])
    assert "another version" in shown("2:somethingelse")


def test_the_ancestors_of_the_tasks_a_worker_gets_are_the_plans(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests(), plan=[
        {"id": "a", "title": "A", "role": "implementer", "needs": ["b"]},
        {"id": "b", "title": "B", "role": "implementer"}])
    tasks = store.tasks(project.id)
    ordered = integration.in_order(tasks, {task.id: plan.ancestors(tasks, task.id) for task in tasks})
    assert [task.id for task in ordered] == ["b", "a"]


def reproducing(*tests):
    """Task b records these reproductions, each in its own done task."""
    import json

    from engine.agents.projects.roles import Execution
    from tests.unit.agents.projects.test_patch_checks import block

    class Reproducer(Writer):
        async def __call__(self, brief, run):
            if run.task.id == "a":
                return await super().__call__(brief, run)
            number = int(run.task.id[1:])
            test = tests[number]
            art = json.dumps({"kind": "reproduction", "reproduced": True, "command": "pytest",
                              "first_result": "1 failed", "regression_test": test})
            return Execution(text=block(artifacts=[art]), changes=[
                FileChange(test, None, "add(1, 1) == 2\n", "")] if test == "test_calc.py" and tests.index(test) == number else [])
    plan_ = [{"id": "a", "title": "Fix", "role": "implementer"}] + [
        {"id": f"r{n}", "title": f"Reproduce {n}", "role": "tester", "needs": ["a"]} for n in range(len(tests))]
    return Reproducer(), plan_


class Reports(FakeTests):
    """The suite passes; the reproductions of `still` fail before and after, those of `silent` never end."""

    def __init__(self, still=(), silent=()):
        super().__init__()
        self.still, self.silent = still, silent

    async def __call__(self, worktree, target):
        if target in self.still:
            self.seen.append((target, "still"))
            return {"passed": 0, "failed": 1, "errors": 0, "failing_names": [target + "::test_bug"],
                    "passed_names": [], "command": "pytest -q " + target}
        if target in self.silent:
            return {"passed": 0, "failed": 0, "errors": 0, "timed_out": True, "command": "pytest -q " + target}
        return await super().__call__(worktree, target)


def test_a_bug_that_still_shows_is_never_verified_by_a_green_suite(services, folder):  # noqa: F811
    writer, steps = reproducing("test_bug.py")
    store, project = run_project(services, folder, writer, Reports(still=("test_bug.py",)), plan=steps)
    found = project.integration["checks"]
    assert found["state"] == checks.FAILED and "test_bug.py" in found["why"]
    assert outcome.of(project, store.tasks(project.id))["level"] == outcome.FAILED
    with pytest.raises(actions.ProjectError, match="not verified"):
        actions.apply(services, store, project)


def test_every_recorded_reproduction_counts_not_only_the_last(services, folder):  # noqa: F811
    writer, steps = reproducing("test_bug.py", "test_calc.py")
    _, project = run_project(services, folder, writer, Reports(still=("test_bug.py",)), plan=steps)
    found = project.integration["checks"]
    assert found["state"] == checks.FAILED and "test_bug.py" in found["why"]
    assert found["proven"]["green"] is False
    writer, steps = reproducing("test_calc.py", "test_calc.py")
    tests = FakeTests()
    _, project = run_project(services, folder, writer, tests, plan=steps)
    assert [target for target, _ in tests.seen] == ["", "test_calc.py", "test_calc.py"], "the same test runs once"
    assert project.integration["checks"]["proven"]["green"] is True


def test_a_reproduction_that_never_ends_leaves_the_patch_unverified(services, folder):  # noqa: F811
    writer, steps = reproducing("test_bug.py")
    _, project = run_project(services, folder, writer, Reports(silent=("test_bug.py",)), plan=steps)
    found = project.integration["checks"]
    assert found["state"] == checks.UNVERIFIED and "test_bug.py" in found["why"]


def test_a_change_of_what_the_patch_uses_reopens_its_checks(services, tmp_path):
    root = tmp_path / "code"
    root.mkdir()
    (root / "calc.py").write_text("from prices import rate\ndef add(a, b):\n    return a - b\n")
    (root / "prices.py").write_text("rate = 1\n")
    (root / "shop.py").write_text("import calc\n")
    (root / "notes.py").write_text("text = 'x'\n")
    (root / "requirements.txt").write_text("rich\n")

    class Fix(Writer):
        async def __call__(self, brief, run):
            execution = await super().__call__(brief, run)
            for change in execution.changes:
                if change.path == "calc.py":
                    change.before = (root / "calc.py").read_text()
                    change.after = change.before.replace("a - b", "a + b")
                    change.before_hash = text_hash(change.before)
            return execution
    store, project = run_project(services, root, Fix(), FakeTests())
    assert set(project.integration["checks"]["uses"]) == {"prices.py", "shop.py", "requirements.txt"}
    (root / "notes.py").write_text("text = 'y'\n")
    assert checks.recheck(project)["state"] == "current", "a file the change has nothing to do with"
    (root / "prices.py").write_text("rate = 'per hour'\n")
    held = checks.recheck(project)
    assert held["state"] == "stale" and held["changed"] == ["prices.py"] and held["rerun"]
    with pytest.raises(actions.ProjectError, match="prices.py"):
        actions.apply(services, store, project)
    assert "a - b" in (root / "calc.py").read_text()
    assert checks.on_folder(project) is True, "run again, the checks are about the folder as it is now"
    asyncio.run(checks.verify(services, project, store.tasks(project.id), FakeTests()))
    assert checks.recheck(project)["state"] == "current" and checks.on_folder(project) is False
    assert sorted(actions.apply(services, store, project)) == ["calc.py", "test_calc.py"]


def test_the_record_that_says_applied_wins_over_a_project_not_saved_in_time(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests())
    integration.apply(services, project)                      # the engine stops before the project is saved
    late = store.load(project.id)
    assert late.integration["status"] == integration.READY
    restored = actions.undo(services, store, late)
    assert len(restored) == 2 and (folder / "calc.py").read_text().endswith("a - b\n")


def test_the_users_own_edit_is_merged_and_the_checks_run_on_the_result(services, tmp_path):
    root = tmp_path / "code"
    root.mkdir()
    original = "def add(a, b):\n    return a - b\n\n\ndef other():\n    return 1\n"
    (root / "calc.py").write_text(original)

    class Fix(Writer):
        async def __call__(self, brief, run):
            execution = await super().__call__(brief, run)
            for change in execution.changes:
                if change.path == "calc.py":
                    change.before, change.after = original, original.replace("a - b", "a + b")
                    change.before_hash = text_hash(original)
            return execution
    store, project = run_project(services, root, Fix(), FakeTests())
    (root / "calc.py").write_text(original.replace("return 1", "return 2  # mine"))
    with pytest.raises(actions.ProjectError, match="calc.py.*merged.*run its checks again"):
        actions.apply(services, store, project)
    assert "a - b" in (root / "calc.py").read_text(), "nothing is written by the merge itself"
    project = store.load(project.id)
    assert project.integration["status"] == integration.READY and checks.on_folder(project)
    assert checks.recheck(project)["state"] == "stale"
    merged = project.integration["patch"]
    assert actions.prepare(services, store, project)["patch"] == merged, "the same work keeps the user's edits merged"
    asyncio.run(checks.verify(services, project, store.tasks(project.id), FakeTests()))
    assert checks.state_of(project) == checks.VERIFIED
    actions.apply(services, store, project)
    text = (root / "calc.py").read_text()
    assert "a + b" in text and "return 2  # mine" in text
    actions.undo(services, store, project)
    assert "return 2  # mine" in (root / "calc.py").read_text() and "a - b" in (root / "calc.py").read_text()


def test_an_edit_of_the_same_lines_is_never_merged_by_guessing(services, folder):  # noqa: F811
    store, project = run_project(services, folder, Writer(), FakeTests())
    mine = "def add(a, b):\n    return b - a\n"
    (folder / "calc.py").write_text(mine)
    before = dict(project.integration)
    with pytest.raises(actions.ProjectError, match="same lines.*calc.py"):
        actions.apply(services, store, project)
    assert (folder / "calc.py").read_text() == mine and not (folder / "test_calc.py").exists()
    assert project.integration["patch"] == before["patch"] and checks.state_of(project) == checks.VERIFIED


def answers(**fields):
    import json

    from engine.agents.projects.handoff import RESULT_FENCE
    data = {"status": "done", "summary": "ok", "evidence": [{"kind": "command", "text": "pytest"}], **fields}
    return "```" + RESULT_FENCE + "\n" + json.dumps(data) + "\n```"


def one_task(services, folder, text, success):  # noqa: F811
    from engine.agents.projects.roles import Execution
    given = []

    async def role(brief, run):
        given.append(brief.render())
        return Execution(text=text, changes=[FileChange("n.py", None, "n = 1\n", "")])
    store, project = run_project(services, folder, role, FakeTests(), plan=[
        {"id": "a", "title": "A", "role": "implementer", "success": success}])
    return store, project, store.task(project.id, "a"), given


def test_a_done_that_says_a_criterion_is_not_met_is_not_done(services, folder):  # noqa: F811
    success = ["export writes a header", "an empty list gives an empty file"]
    _, _, task, given = one_task(services, folder, answers(criteria={"1": "met: tests pass", "2": "not met: crashes"}),
                                 success)
    assert "1. export writes a header" in given[0] and '"criteria"' in given[0]
    assert task.status == "failed" and "an empty list gives an empty file" in task.note


def test_a_criterion_nobody_answered_is_named_never_assumed(services, folder):  # noqa: F811
    store, project, task, _ = one_task(services, folder, answers(criteria={"1": "met: seen"}), ["one", "two"])
    assert task.status == DONE
    said = " ".join(outcome.of(project, [task])["evidence"])
    assert "a 2 (two)" in said and "one" not in said.replace("no one", "")
    _, project, task, given = one_task(services, folder, answers(), [])
    assert '"criteria"' not in given[0] and "criteria" not in " ".join(outcome.of(project, [task])["evidence"])


def test_a_task_run_again_knows_what_already_failed(services, folder):  # noqa: F811
    from engine.agents.projects.roles import Execution
    given = []

    async def role(brief, run):
        given.append(brief.render())
        if len(given) == 1:
            return Execution(text=answers(status="blocked", blockers=["patching the parser breaks its cache"]))
        return Execution(text=answers(), changes=[FileChange("n.py", None, "n = 1\n", "")])
    store, project = run_project(services, folder, role, FakeTests(), plan=[
        {"id": "a", "title": "A", "role": "implementer"}])
    given[1:] = []
    actions.reopen(store, store.load(project.id), "a", "try again")

    async def go():
        return await runtime.coordinator_for(services, store, store.load(project.id), role,
                                             known=lambda name: False).run()
    asyncio.run(go())
    assert "patching the parser breaks its cache" not in given[0]
    assert "patching the parser breaks its cache" in given[1] and "Already tried" in given[1]
