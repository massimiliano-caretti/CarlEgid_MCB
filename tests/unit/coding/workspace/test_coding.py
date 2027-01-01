"""
Wave 2, F-B2 (engine/coding): regression tests of the decided fixes.

  - project_hooks / app_check: the sandbox plan's environment (no secrets) is used, also in limits-only mode
  - project_hooks: a placeholder already quoted ('{file}' / "{file}") keeps the shlex.quote protection
  - review_on_demand: git gets the engine's environment minus the secret-looking variables (HOME and PATH kept)
  - localization.map_to_repo: a trace path that resolves outside the project root is refused
  - worktrees.create: an exception of the uncommitted-changes overlay removes the worktree and its branch
  - lessons.learn: the existence check does not count a use of the lesson
  - go_resolve: `go doc` runs with -mod=readonly (never rewrites go.mod)
  - assist turn-end gate: blocking findings after the last round go to the information note and the trace
  - cutoff.symbol_known: LIKE wildcards escaped, package matched exactly (pkg or pkg.sub)
  - mutation: a mutant whose run ended in "error" is not counted killed
  - checkpoints: restore runs under the store lock
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SECRET = "CARLEGID_WAVE2_API_TOKEN"


class _FakePlan:
    """A limits-only plan: no prefix, environment without the secret."""
    prefix: list[str] = []

    def environment(self, base=None):
        env = dict(os.environ if base is None else base)
        env.pop(SECRET, None)
        return env


# --------------------------------------------------------------------------- #
# project_hooks
# --------------------------------------------------------------------------- #

def test_run_hook_uses_the_plan_environment_and_keeps_quoting(tmp_path, monkeypatch):
    from engine.coding.workspace import hook_protocol, project_hooks
    from engine.sandbox import core as sandbox

    monkeypatch.setenv(SECRET, "s3cret")
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda *a, **k: _FakePlan())
    seen = {}

    async def fake_run_process(command, cwd, timeout_s, env, stdin):     # the hooks' runner (stdin JSON, stdout apart)
        seen.update(command=command, base_env=env, stdin=stdin)
        return 0, "", ""
    monkeypatch.setattr(hook_protocol, "run_process", fake_run_process)

    hook = SimpleNamespace(command="echo '{file}' \"{file}\" {file}", timeout_s=10, event="after_edit",
                           claude_format=False)
    bad = tmp_path / "a'; touch pwned; '.py"
    outcome = asyncio.run(project_hooks.run_hook(SimpleNamespace(), SimpleNamespace(conversation_id="c"), hook, tmp_path, bad))
    assert seen["base_env"] is not None and SECRET not in seen["base_env"]
    # the command, run by bash, prints the path three times and never runs the injected `touch`
    done = subprocess.run(["/bin/bash", "-c", outcome.command], cwd=tmp_path, capture_output=True, text=True)
    assert done.stdout.strip() == " ".join([str(bad)] * 3)
    assert not (tmp_path / "pwned").exists()


def test_app_check_launcher_uses_the_plan_environment(tmp_path, monkeypatch):
    from engine.coding.verification import app_check
    from engine.sandbox import core as sandbox

    monkeypatch.setenv(SECRET, "s3cret")
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda *a, **k: _FakePlan())
    context = SimpleNamespace(services=SimpleNamespace(shells=None), conversation_id="c")
    launch = app_check.sandboxed_launcher(context)

    async def go():
        app = await launch(f'echo "[${SECRET}][$APPVAR]"', tmp_path, {"APPVAR": "x"}, tmp_path / "logs" / "app.log")
        await app.process.wait()
    asyncio.run(go())
    assert (tmp_path / "logs" / "app.log").read_text().strip() == "[][x]"


def test_app_check_launcher_passes_the_plan_to_the_chat_terminal(tmp_path, monkeypatch):
    from engine.coding.verification import app_check
    from engine.sandbox import core as sandbox

    plan = _FakePlan()
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda *a, **k: plan)
    seen = {}

    async def start_background(conversation_id, name, line, cwd, log_dir, plan=None):
        seen.update(line=line, plan=plan)
        process = await asyncio.create_subprocess_shell(line, executable="/bin/bash", cwd=str(cwd),
                                                        stdout=asyncio.subprocess.PIPE)
        out, _ = await process.communicate()
        seen["output"] = out.decode()
        return SimpleNamespace(process=process, log_path=log_dir / f"{name}.log")

    shells = SimpleNamespace(start_background=start_background, stop_background=None)
    context = SimpleNamespace(services=SimpleNamespace(shells=shells), conversation_id="c")
    asyncio.run(app_check.sandboxed_launcher(context)('echo "$APPVAR" && echo two', tmp_path, {"APPVAR": "v 1"},
                                                     tmp_path / "logs" / "app.log"))
    assert seen["plan"] is plan
    assert seen["output"].split("\n")[:2] == ["v 1", "two"]


# --------------------------------------------------------------------------- #
# review_on_demand
# --------------------------------------------------------------------------- #

def test_review_git_environment_drops_secrets_only(monkeypatch):
    from engine.coding.strategies import review_on_demand
    from engine.sandbox import git_safety

    monkeypatch.setattr(git_safety, "git_argv", lambda root, *args, cwd_option=True: ["git", *args])
    monkeypatch.setenv(SECRET, "s3cret")
    monkeypatch.setenv("HOME", "/home/someone")
    monkeypatch.setenv("PATH", "/opt/custom/bin:/usr/bin")
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "out", "")
    monkeypatch.setattr(review_on_demand.subprocess, "run", fake_run)
    assert review_on_demand._git(Path("/tmp"), "status") == "out"
    env = seen["env"]
    assert SECRET not in env and env["HOME"] == "/home/someone" and env["PATH"] == "/opt/custom/bin:/usr/bin"
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["LC_ALL"] == "C"


# --------------------------------------------------------------------------- #
# localization
# --------------------------------------------------------------------------- #

def test_map_to_repo_refuses_paths_outside_the_project(tmp_path):
    from engine.coding.analysis.localization import map_to_repo

    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x = 1\n")
    (tmp_path / "secret.py").write_text("x = 2\n")
    resolved = str(root.resolve())
    assert map_to_repo(f"{resolved}/../secret.py", root, []) == ""
    assert map_to_repo("../secret.py", root, []) == ""
    assert map_to_repo(f"{resolved}/src/a.py", root, []) == "src/a.py"
    assert map_to_repo("src/a.py", root, []) == "src/a.py"


# --------------------------------------------------------------------------- #
# worktrees
# --------------------------------------------------------------------------- #

def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_worktree_overlay_failure_removes_registration_and_branch(tmp_path, monkeypatch):
    from engine.coding.workspace.worktrees import BRANCH_PREFIX, WorktreeManager

    project = tmp_path / "proj"
    project.mkdir()
    _git(project, "init", "-q")
    (project / "a.py").write_text("x = 1\n")
    _git(project, "add", ".")
    _git(project, "commit", "-qm", "init")
    manager = WorktreeManager(tmp_path / "wt")

    async def broken(self, source, tree):
        raise OSError("disk full")
    monkeypatch.setattr(WorktreeManager, "_overlay_uncommitted", broken)
    with pytest.raises(OSError):
        asyncio.run(manager.create(project, "group1", 1))
    assert BRANCH_PREFIX not in _git(project, "branch", "--list")
    assert _git(project, "worktree", "list").strip().count("\n") == 0        # only the main working tree


# --------------------------------------------------------------------------- #
# lessons
# --------------------------------------------------------------------------- #

def test_learn_existence_check_does_not_count_uses(tmp_path):
    from engine.coding.turn.lessons import LessonStore, PendingError
    from engine.storage.database import Database

    store = LessonStore(Database(tmp_path / "db.sqlite"))
    store.save("ValueError: bad", "check the input", None)

    class Model:
        calls = 0

        async def chat(self, *a, **k):
            Model.calls += 1
            return {"content": "lesson"}
    asyncio.run(store.learn(Model(), "m", [PendingError("t", "ValueError: bad", "text")], None))
    assert Model.calls == 0                                   # already known: not summarised again
    uses = store._db.query("SELECT uses FROM code_lessons")[0]["uses"]
    assert uses == 0
    asyncio.run(store.learn(Model(), "m", [PendingError("t", "KeyError: k", "text")], None))
    assert Model.calls == 1 and store.count(None) == 2


# --------------------------------------------------------------------------- #
# go_resolve
# --------------------------------------------------------------------------- #

def test_go_doc_never_rewrites_go_mod(tmp_path, monkeypatch):
    from engine.coding.assist.api import go_resolve
    from engine.coding.assist.api.model import ApiName
    from engine.coding.assist.api.render import render_card

    monkeypatch.setattr(go_resolve.shutil, "which", lambda name: "/usr/bin/go")
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 1, "", "go: updates to go.mod needed; to update it:\n\tgo mod tidy")
    monkeypatch.setattr(go_resolve.subprocess, "run", fake_run)
    name = ApiName(name="foo.Bar", language="go", package="example.com/foo")
    results = go_resolve.resolve_go(tmp_path, [name])
    assert "-mod=readonly" in seen["env"]["GOFLAGS"] and "-mod=mod" not in seen["env"]["GOFLAGS"].split()
    assert render_card(list(results.values())) == ""          # the failure shows no card


# --------------------------------------------------------------------------- #
# assist turn-end gate
# --------------------------------------------------------------------------- #

def test_gate_keeps_blocking_findings_after_the_last_round(tmp_path):
    from engine.coding.assist import loop_hooks

    notes, events = [], []
    tracker = SimpleNamespace(pending_note=lambda: "Call sites still using an old signature: a.py:3",
                              possible_note=lambda: "")
    session = SimpleNamespace(edits_at_gate=-1, gate_rounds=loop_hooks.MAX_GATE_ROUNDS, _call_sites=tracker,
                              constraints=[], root=tmp_path, probed=True, wants=lambda name: False)
    loop = SimpleNamespace(assist=session, modified_files={tmp_path / "a.py"}, _edits_done=1,
                           _services=SimpleNamespace(checkpoints=None), _ctx=SimpleNamespace(),
                           add_note=notes.append,
                           _trace=SimpleNamespace(event=lambda *a, **k: events.append((a, k))))
    assert asyncio.run(loop_hooks.turn_end_gate(loop)) is False
    assert notes and notes[0].startswith("[Checks of this turn (information") and "a.py:3" in notes[0]
    assert any("a.py:3" in a[1] for a, _k in events)


# --------------------------------------------------------------------------- #
# cutoff
# --------------------------------------------------------------------------- #

class _Index:
    def __init__(self, modules: list[str]):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT);"
                              "CREATE TABLE refs(file_id INTEGER, callee TEXT);"
                              "CREATE TABLE imports(file_id INTEGER, module TEXT);")
        for number, module in enumerate(modules, 1):
            self.db.execute("INSERT INTO files VALUES (?, ?)", (number, f"f{number}.py"))
            self.db.execute("INSERT INTO refs VALUES (?, 'get')", (number,))
            self.db.execute("INSERT INTO imports VALUES (?, ?)", (number, module))

    def query(self, sql, params=()):
        return self.db.execute(sql, params).fetchall()


@pytest.mark.parametrize("modules,package,expected", [
    (["requests"], "requests", True),
    (["requests.adapters"], "requests", True),
    (["lodash/fp"], "lodash", True),
    (["requests_toolbelt"], "requests", False),          # another package sharing the prefix
    (["requestsX"], "requests", False),
    (["myXpkg"], "my_pkg", False),                        # "_" is not a wildcard
    (["anything"], "%", False),                           # "%" is not a wildcard
])
def test_symbol_known_matches_the_package_exactly(tmp_path, monkeypatch, modules, package, expected):
    import engine.coding.repo_index as repo_index
    from engine.coding.knowledge.cutoff import symbol_known

    monkeypatch.setattr(repo_index, "existing_index", lambda root: _Index(modules))
    assert symbol_known(tmp_path, "new.py", package, f"{package}.get") is expected


# --------------------------------------------------------------------------- #
# mutation
# --------------------------------------------------------------------------- #

def test_mutant_run_error_is_not_counted_killed(tmp_path):
    from engine.coding.verification import mutation

    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    tester = mutation.MutationTester(root, SimpleNamespace(name="pytest"), work_dir=tmp_path / "work")
    states = iter(["passed"] + ["error"] * 100)

    async def run_tests(copy_root, selection, timeout):
        return next(states), 0.01, []

    async def no_editable(copy_root, files):
        return False
    tester._run_tests, tester._editable_install = run_tests, no_editable
    selection = SimpleNamespace(empty=False, full=True, items=lambda: [])
    report = asyncio.run(tester.run({"calc.py": "def add(a, b):\n    return a\n"}, selection=selection, budget_s=60))
    assert report.mutants and all(m.status == mutation.ERROR for m in report.mutants)
    assert report.killed == [] and report.score is None
    assert report.to_dict()["errors"] == len(report.mutants)


# --------------------------------------------------------------------------- #
# checkpoints
# --------------------------------------------------------------------------- #

def test_restore_waits_for_the_store_lock(tmp_path):
    from engine.coding.workspace.checkpoints import CheckpointStore

    store = CheckpointStore(tmp_path / "cp")
    target = tmp_path / "f.txt"
    target.write_text("old")
    store.begin("c1", "turn")
    store.save_original("c1", target, b"old")
    target.write_text("new")
    finished = threading.Event()
    with store._lock:
        worker = threading.Thread(target=lambda: (store.restore("c1", 1), finished.set()))
        worker.start()
        time.sleep(0.2)
        assert not finished.is_set()                         # restore waits for the lock
        assert target.read_text() == "new"
    worker.join(5)
    assert finished.is_set() and target.read_text() == "old"
    assert [r["number"] for r in store.reverts("c1")] == [1]
