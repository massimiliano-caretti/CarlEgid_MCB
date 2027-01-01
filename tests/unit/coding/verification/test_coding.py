"""
To-do list 2, block 5 (coding):

  C1  deterministic failure classes (engine/coding/verification/failure_classes.py) and the note of the repair loop;
  C2  tests selected from the git co-change history, with the reason ("why these tests");
  C4  the "partial" status of the verification card when nothing failed but not everything was checked;
  C5  "Review my diff": the working tree reviewed on demand (engine/coding/strategies/review_on_demand.py, POST /api/editor/review-diff);
  C6  the arena gated by the strategy budget like the other strategies;
  C7  skills and workflow examples learned from a turn become proposals the user confirms (learning_proposals.py);
  C8  benchmark extras: summary per language, quality columns, shell commands, resources, HTML report, release gate;
  C9  the git HEAD of the project in the run record and the diagnostic bundle with the secrets masked.
"""

from __future__ import annotations

import asyncio
import importlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.coding.verification import failure_classes as fc

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LOCAL = ("127.0.0.1", 50000)
GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")

from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench", "release")
bench = importlib.import_module("run_coding_bench")

SCRIPT = "import csv, json, sys\n\nrows = list(csv.DictReader(open(sys.argv[1])))\nprint(json.dumps(rows))\nprint(len(rows))\n"
GOOD_JSON = ('{"summary": "one bug", "findings": [{"severity": "high", "category": "edge_case", '
             '"message": "division by zero not handled", "evidence": "calc.py:3"}]}')
AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.runner = application.state.chat_runner
        yield client


def git(root: Path, *args: str) -> str:
    completed = subprocess.run([GIT, "-c", "user.email=t@example.com", "-c", "user.name=T", *args], cwd=root,
                               check=True, capture_output=True, text=True)
    return completed.stdout


def repo_with_commits(root: Path, commits: list[dict[str, str]]) -> None:
    """A git repository with one commit per dict of {relative path: content}."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for files in commits:
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "step")


def offline_embeddings(services) -> None:
    async def embed(model, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]
    services.ollama.embed = embed


def chat_with_answer(services) -> str:
    chat = services.conversations.create_conversation()
    services.conversations.add_message(chat["id"], "user", "convert the csv to json")
    services.conversations.add_message(chat["id"], "assistant", "Done with a script.")
    return chat["id"]


# --------------------------------------------------------------------------- #
# C1: failure classes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, kind, detail", [
    ("ModuleNotFoundError: No module named 'requests'", fc.DEPENDENCY, "requests"),
    ("ModuleNotFoundError: No module named 'app.utils'", fc.IMPORT, "app.utils"),
    ("ImportError: cannot import name 'parse' from 'app.cli' (/w/app/cli.py)", fc.IMPORT, "parse from app.cli"),
    ("ImportError: cannot import name 'Retry' from 'urllib3'", fc.DEPENDENCY, "Retry from urllib3"),
    ("Error: Cannot find module 'left-pad'", fc.DEPENDENCY, "left-pad"),
    ('  File "app/cli.py", line 3\n    def f(:\nSyntaxError: invalid syntax', fc.SYNTAX, ""),
    ("PermissionError: [Errno 13] Permission denied: '/etc/x'", fc.ENVIRONMENT, "PermissionError"),
    ("ConnectionError: Connection refused by 127.0.0.1:5432", fc.ENVIRONMENT, "Connection refused"),
    ("E   TypeError: add() got an unexpected keyword argument 'c'", fc.API, ""),
    ("E   AttributeError: 'Parser' object has no attribute 'parse_date'", fc.API, ""),
    ("E   TimeoutError: timed out", fc.TIMEOUT, ""),
    ("E   AssertionError: assert 5 == 6", fc.ASSERTION, ""),
    ("something odd happened", fc.UNKNOWN, ""),
])
def test_failure_classes_from_the_text_alone(text, kind, detail):
    cls = fc.classify_failure(text, modules={"app"})
    assert cls.kind == kind
    assert cls.detail == detail
    assert (cls.hint == "") == (kind == fc.UNKNOWN)


def test_an_assertion_inside_a_test_changed_this_turn_sends_to_the_request():
    text = ('Traceback (most recent call last):\n  File "/w/app/core.py", line 10, in f\n'
            '  File "/w/tests/test_new.py", line 12, in test_x\n    assert f() == 2\nAssertionError: assert 1 == 2')
    own = fc.classify_failure(text, changed_tests={"tests/test_new.py"})
    assert own.kind == fc.OWN_TEST and "the request" in own.hint and "before the code" not in own.hint
    assert fc.classify_failure(text, changed_tests={"tests/test_old.py"}).kind == fc.ASSERTION
    assert fc.classify_failure(text).kind == fc.ASSERTION
    api_text = '  File "tests/test_new.py", line 4, in test_y\nTypeError: g() takes 1 positional argument but 2 were given'
    assert fc.classify_failure(api_text, changed_tests={"tests/test_new.py"}).kind == fc.BAD_TEST
    assert fc.classify_failure(api_text).kind == fc.API


def test_an_exception_in_the_code_is_not_a_failed_expectation():
    """v2/23: `assert f(x) == 1` is quoted by a TypeError raised inside f, and was read as "the behaviour differs"."""
    text = ("tests/test_new.py:4: in test_y\n    assert total([1, None]) == 1\napp/core.py:3: in total\n    return sum(x)\n"
            "E   TypeError: unsupported operand type(s) for +: 'int' and 'NoneType'")
    cls = fc.classify_failure(text, changed_tests={"tests/test_new.py"})
    assert (cls.kind, cls.detail) == (fc.EXCEPTION, "TypeError")
    assert fc.classify_failure("name: 'AssertionError'\n  expected: 1").kind == fc.ASSERTION
    assert fc.classify_failure("E   app.errors.LimitError: too much").kind == fc.EXCEPTION


def test_classification_note_names_the_kinds_with_their_hints():
    classes = fc.classify_failures({
        "tests/test_a.py::test_a": "ModuleNotFoundError: No module named 'yaml'",
        "tests/test_b.py::test_b": "boom",
        "tests/test_c.py::test_c": "E   AssertionError: assert [] == [1]",
    }, modules=set())
    note = fc.classification_note(classes)
    assert note.startswith("Why the tests fail")
    assert "dependency [yaml]" in note and "install_package" in note and "test_a" in note
    assert "assertion" in note and "test_c" in note
    assert "test_b" not in note                                   # unknown: nothing to say
    assert fc.classification_note({"t": fc.FailureClass(fc.UNKNOWN)}) == ""


def test_project_modules_are_the_importable_names_of_the_project(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "tool.py").write_text("", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.py").write_text("", encoding="utf-8")
    for ignored in ("tests", "_private", "node_modules", ".git"):
        (tmp_path / ignored).mkdir()
    assert fc.project_modules(tmp_path) == {"pkg", "tool", "lib"}


# --------------------------------------------------------------------------- #
# C2: co-change history
# --------------------------------------------------------------------------- #

@needs_git
def test_tests_committed_together_with_the_source_are_selected_with_the_reason(tmp_path):
    from engine.coding.verification import impact

    root = tmp_path / "repo"
    repo_with_commits(root, [
        {"src/app.py": "A = 1\n", "tests/test_app.py": "def test_a(): pass\n", "README.md": "x\n"},
        {"src/app.py": "A = 2\n", "tests/test_app.py": "def test_a(): assert 2\n"},
        {"src/app.py": "A = 3\n", "tests/test_app.py": "def test_a(): assert 3\n", "tests/test_other.py": "def test_o(): pass\n"},
    ])
    chosen = impact.co_change_tests(root, ["src/app.py"], ["tests/test_app.py", "tests/test_other.py"])
    assert chosen == {"tests/test_app.py": "changed together with src/app.py in 3 commits"}
    assert impact.co_change_tests(root, ["README.md"], ["tests/test_other.py"]) == {}        # only once together
    assert impact.co_change_tests(tmp_path / "nowhere", ["src/app.py"], ["tests/test_app.py"]) == {}


def test_the_evidence_log_keeps_why_each_test_was_selected():
    from engine.coding.verification.evidence import EvidenceLog

    log = EvidenceLog()
    assert log.test_selection == {}
    log.test_selection = {"tests/test_app.py": "imports src/app.py"}
    assert EvidenceLog().test_selection == {}                     # per instance, not shared


# --------------------------------------------------------------------------- #
# C4: partially verified
# --------------------------------------------------------------------------- #

def test_partially_verified_when_nothing_failed_but_not_everything_was_checked():
    from engine.agents.review.card import partially_verified

    green = {"ok": True, "full_suite": "passed"}
    assert partially_verified({"ok": True, "full_suite": "not_run"}, [], [], "standard")
    assert partially_verified({"ok": True, "full_suite": ""}, [], [], "thorough")
    assert not partially_verified({"ok": True, "full_suite": "not_run"}, [], [], "light")   # light never runs it all
    assert not partially_verified(green, [], [], "standard")
    assert partially_verified(green, [{"text": "mutation testing skipped"}], [], "thorough")
    assert partially_verified(green, [], [{"status": "unchecked"}], "standard")
    assert not partially_verified(green, [], [{"status": "met"}], "standard")


# --------------------------------------------------------------------------- #
# C5: review on demand
# --------------------------------------------------------------------------- #

class FakeSession:
    def __init__(self, answers):
        self.answers = list(answers)
        self.tasks: list[str] = []
        self.model_name = "coder:30b"

    async def start(self, task):
        self.tasks.append(task)
        return self.answers.pop(0)

    async def follow_up(self, note):
        return self.answers.pop(0) if self.answers else ""


def factory_for(session):
    async def factory(steps):
        return session
    return factory


@needs_git
def test_the_working_tree_is_reviewed_with_new_files_and_without_binaries(services, tmp_path):
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError, review_working_tree, working_tree_diff

    root = tmp_path / "repo"
    repo_with_commits(root, [{"calc.py": "def div(a, b):\n    return a / b\n"}])
    (root / "calc.py").write_text("def div(a, b):\n    # changed\n    return a / b\n", encoding="utf-8")
    (root / "new_tool.py").write_text("print('new')\n", encoding="utf-8")
    (root / "image.bin").write_bytes(b"\xff\xfe\x00binary")
    diff = working_tree_diff(root, 100_000)
    assert "+    # changed" in diff and "new_tool.py" in diff and "+print('new')" in diff
    assert "image.bin" not in diff
    assert len(working_tree_diff(root, 50)) == 50

    session = FakeSession([GOOD_JSON])
    result = run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))
    assert result["ran"] and result["model"] == "coder:30b" and result["root"] == str(root)
    [finding] = result["findings"]
    assert finding["file"] == str(root / "calc.py") and finding["line"] == 3 and finding["severity"] == "high"
    assert result["diagnostics"] == [{"file": str(root / "calc.py"), "line": 3, "message": "division by zero not handled",
                                      "severity": "high", "source": "CarlEgid review"}]
    assert "calc.py" in session.tasks[0] and "new_tool.py" in session.tasks[0]

    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "all")
    assert run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))["ran"] is False
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ReviewOnDemandError) as error:
        run(review_working_tree(services, None, str(plain), None))
    assert error.value.status == 400
    with pytest.raises(ReviewOnDemandError) as error:
        run(review_working_tree(services, None, str(tmp_path / "missing"), None))
    assert error.value.status == 404


@needs_git
def test_review_diff_route_is_for_the_owner_and_the_own_chats(api, tmp_path):
    services = api.services
    assert "review_diff" in api.get("/api/editor/capabilities").json()["features"]
    assert api.post("/api/editor/review-diff", json={"conversation_id": "nope"}).status_code == 404
    assert api.post("/api/editor/review-diff", json={"path": str(tmp_path)}).status_code == 400     # not a git repository
    assert api.post("/api/editor/review-diff", json={}).status_code == 400                           # no folder at all
    root = tmp_path / "repo"
    repo_with_commits(root, [{"a.py": "x = 1\n"}])
    chat = services.conversations.create_conversation()
    services.conversations.update_conversation(chat["id"], code_folder=str(root))
    body = api.post("/api/editor/review-diff", json={"conversation_id": chat["id"]}).json()
    assert body["ran"] is False and body["findings"] == [] and "No uncommitted changes" in body["summary"]


# --------------------------------------------------------------------------- #
# C6: the arena asks the strategy budget
# --------------------------------------------------------------------------- #

LONG_REQUEST = ("Fix add in calc.py: add(2, 3) must return 5. The function is used by the billing report and by the "
                "command line tool, so keep its signature exactly as it is, do not rename anything, keep the module "
                "free of new imports and make sure the existing test in test_calc.py passes after the change.")


class FakeTrace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", problem=True, **data):
        self.events.append((kind, text, data))


class FakeRecorder:
    def __init__(self):
        self.parts = {}

    def set_part(self, part, value):
        self.parts[part] = value


def measured_budget(tmp_path, name: str, prefill_tps: float, gen_tps: float, budget_s: float):
    from engine.agents.strategy import strategy_budget as S

    store = S.SpeedStore(tmp_path / f"{name}.json")
    for _ in range(3):
        store.record_call("m", "machine", 2000, 2000 / prefill_tps, 300, 300 / gen_tps, new_prompt_tokens=2000)
    budget = S.TurnBudget(store=store, model="m", machine="machine", mode=S.MODE_AUTO, budget_s=budget_s,
                          budget_source="request", started=1000.0, max_steps=30, text=LONG_REQUEST, score=None,
                          clock=lambda: 1000.0)
    budget.trace, budget.recorder, budget.loop = FakeTrace(), FakeRecorder(), None
    return budget


def test_the_arena_attempts_follow_the_measured_speed(tmp_path):
    fast = measured_budget(tmp_path, "fast", prefill_tps=5000, gen_tps=200, budget_s=3600)
    assert fast.active and fast.arena(3) == 3
    slow = measured_budget(tmp_path, "slow", prefill_tps=40, gen_tps=4, budget_s=240)
    assert slow.active and slow.arena(3) == 0
    assert any(kind == "strategy_budget" or "arena" in str(data) for kind, _, data in slow.trace.events)


def test_the_arena_tool_skips_when_fewer_than_two_attempts_fit(tmp_path):
    from engine.tools.orchestration.arena import ArenaTool

    async def status(_text):
        return None

    asked = []

    def arena(count):
        asked.append(count)
        return 1

    context = SimpleNamespace(project_root=tmp_path, agent_label="", status=status, strategy_budget=SimpleNamespace(arena=arena))
    result = run(ArenaTool()._run({"task": "add a --json flag", "attempts": 3}, context))
    assert result.ok and "Arena skipped" in result.output and asked == [3]


# --------------------------------------------------------------------------- #
# C7: learning proposals
# --------------------------------------------------------------------------- #

def test_a_script_that_solved_the_task_is_proposed_as_a_skill_not_saved(services):
    from engine.agents.chat.post_turn import PostTurnMixin
    from engine.memory.learning_proposals import confirm_learning_proposal, propose_skill

    offline_embeddings(services)
    chat = chat_with_answer(services)
    events = []

    async def emit(event):
        events.append(event)

    class Runner(PostTurnMixin):
        def __init__(self):
            self._services = services

    loop = SimpleNamespace(successful_scripts=[{"code": SCRIPT, "filename": "csv_to_json.py"}], tool_log=[("run_python", True)])
    run(Runner()._learn_skill(loop, "convert the csv to json", None, chat, emit))
    assert services.skills.list(None) == []                       # nothing saved silently
    [card] = services.conversations.list_messages(chat)[-1]["attachments"]
    assert card["kind"] == "proposal" and card["proposal_kind"] == "skill" and card["text"] == "csv_to_json"
    assert card["code"].startswith("import csv") and card["language"] == "python"
    assert run(propose_skill(services, chat, None, "csv_to_json", "again", SCRIPT, emit)) is None   # already proposed

    saved = run(confirm_learning_proposal(services, card["proposal_id"], None, "csv to json"))
    assert saved["status"] == "confirmed" and saved["skill_id"] and saved["text"] == "csv to json"
    [skill] = services.skills.list(None)
    assert skill["id"] == saved["skill_id"] and skill["code"].startswith("import csv")
    assert "csv" in skill["name"] and "json" in skill["name"]

    # Without a chat to show the card (specialists, automations) the skill is saved directly, as before
    run(Runner()._learn_skill(loop, "convert again", None))
    assert len(services.skills.list(None)) >= 1


def test_a_workflow_example_is_proposed_and_confirmed_through_the_api(api):
    from engine.agents.tool_choice.workflow_examples import WorkflowExampleStore
    from engine.memory.learning_proposals import propose_workflow

    services = api.services
    chat = chat_with_answer(services)

    async def emit(event):
        return None

    proposal = run(propose_workflow(services, chat, None, "run-1", "Add a --json flag to the CLI", ["edit cli.py", "run tests"],
                                    "m", "emb", [0.1, 0.2], emit))
    assert proposal["kind"] == "workflow" and proposal["status"] == "pending"
    assert WorkflowExampleStore(services.database).count(None) == 0
    shown = api.get(f"/api/proposals/{proposal['id']}").json()
    assert shown["steps"] == ["edit cli.py", "run tests"] and "user_id" not in shown
    [card] = services.conversations.list_messages(chat)[-1]["attachments"]
    assert card["proposal_kind"] == "workflow" and card["steps"] == ["edit cli.py", "run tests"]

    confirmed = api.post(f"/api/proposals/{proposal['id']}/confirm", json={}).json()
    assert confirmed["status"] == "confirmed" and confirmed["example_id"]
    assert WorkflowExampleStore(services.database).count(None) == 1
    assert api.post(f"/api/proposals/{proposal['id']}/confirm", json={}).status_code == 409   # only once

    other = run(propose_workflow(services, chat, None, "run-2", "Another request", ["step"], "m", "emb", [0.1], emit))
    assert api.post(f"/api/proposals/{other['id']}/dismiss").status_code == 200
    assert api.post(f"/api/proposals/{other['id']}/confirm", json={}).status_code == 409
    assert WorkflowExampleStore(services.database).count(None) == 1


# --------------------------------------------------------------------------- #
# C8: benchmark extras
# --------------------------------------------------------------------------- #

def test_bench_summary_per_language_with_the_quality_columns():
    rows = [
        {"task": "a", "category": "fix", "language": "python", "passed": True, "seconds": 10, "steps": 3, "shell_commands": 2,
         "secrets_in_diff": 0, "rollback_ok": True, "patch_applies": True, "build_ok": None, "peak_vram_mb": 4000, "peak_ram_mb": 8000},
        {"task": "b", "category": "fix", "language": "node", "passed": False, "seconds": 20, "steps": 5, "shell_commands": 1,
         "secrets_in_diff": 1, "rollback_ok": False, "patch_applies": False, "build_ok": False, "peak_vram_mb": 5000, "peak_ram_mb": 7000},
        {"task": "c", "category": "feature", "language": "python", "skipped": True},
    ]
    by_language = {row["category"]: row for row in bench.summarize(rows, "language")}
    assert set(by_language) == {"python", "node", "ALL"}
    assert by_language["python"]["tasks"] == 2 and by_language["python"]["ran"] == 1 and by_language["python"]["pass_rate"] == 1.0
    assert by_language["node"]["secrets_in_diff"] == 1 and by_language["node"]["rollback_failed"] == 1
    assert by_language["node"]["patch_broken"] == 1 and by_language["node"]["build_failed"] == 1
    everything = by_language["ALL"]
    assert everything["shell_commands"] == 3 and everything["peak_vram_mb"] == 5000 and everything["peak_ram_mb"] == 8000
    assert everything["pass_rate"] == 0.5
    assert bench.shell_command_count({"run_shell": 2, "shell_session": 1, "read_file": 4}) == 3
    assert bench.shell_command_count(None) == 0


@needs_git
def test_bench_quality_extras_secrets_patch_and_build(tmp_path):
    root = tmp_path / "work"
    repo_with_commits(root, [{"app.py": "x = 1\n"}])
    (root / "app.py").write_text(f"x = 2\ntoken = '{AWS_KEY}'\n", encoding="utf-8")
    diff_path = tmp_path / "changes.diff"
    diff_path.write_text(git(root, "diff"), encoding="utf-8")
    task = SimpleNamespace(spec={"build_command": "{python} -c 'print(1)'"})
    extras = bench.quality_extras(task, root, diff_path, Path(sys.executable))
    assert extras["patch_applies"] is True and extras["secrets_in_diff"] >= 1 and extras["build_ok"] is True
    failing = SimpleNamespace(spec={"build_command": "{python} -c 'raise SystemExit(3)'"})
    assert bench.quality_extras(failing, root, diff_path, Path(sys.executable))["build_ok"] is False
    (root / "app.py").write_text("x = 3\n", encoding="utf-8")       # the diff no longer matches the tree
    assert bench.quality_extras(SimpleNamespace(spec={}), root, diff_path, None)["patch_applies"] is False
    assert bench.quality_extras(SimpleNamespace(spec={}), root, tmp_path / "none.diff", None) == {
        "secrets_in_diff": None, "patch_applies": None, "build_ok": None}


def test_bench_resource_sampler_reads_the_machine_without_a_gpu():
    sampler = bench.ResourceSampler(nvidia_smi="")
    sampler.sample()
    assert sampler.peak_ram_mb and sampler.peak_ram_mb > 0 and sampler.peak_vram_mb is None
    assert sampler.start().stop()[0] >= sampler.peak_ram_mb


def test_bench_html_report_and_release_gate_flags(tmp_path):
    rows = [{"task": "v2/t1", "category": "fix", "language": "python", "passed": True, "seconds": 1, "steps": 2}]
    path = tmp_path / "report.html"
    bench.write_html_report(path, rows, {"Summary per category": bench.summarize(rows), "Summary per language": []})
    html = path.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and "<table" in html and "v2/t1" in html and "Summary per category" in html
    assert "Summary per language" not in html                      # an empty table is left out
    out = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "bench" / "run_coding_bench.py"), "--help"],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "--gate-pass-rate" in out.stdout and "--html" in out.stdout
    gate = PROJECT_ROOT / "scripts" / "release" / "release_gate.sh"
    assert gate.stat().st_mode & 0o111 and "--repeat 3" in gate.read_text(encoding="utf-8")
    assert (PROJECT_ROOT / "docs" / "BENCH_OPENHANDS.md").read_text(encoding="utf-8").count("--compare-tool") >= 2


# --------------------------------------------------------------------------- #
# C9: git HEAD of the turn, diagnostic bundle
# --------------------------------------------------------------------------- #

@needs_git
def test_git_head_is_recorded_and_the_bundle_masks_secrets(api, tmp_path):
    from engine.agents.runs import task_store as ts

    services = api.services
    root = tmp_path / "repo"
    repo_with_commits(root, [{"a.py": "x = 1\n"}])
    head = git(root, "rev-parse", "HEAD").strip()
    chat = services.conversations.create_conversation()
    services.conversations.update_conversation(chat["id"], code_folder=str(root))
    assert api.runner._git_head(chat["id"]) == head
    assert api.runner._git_head(services.conversations.create_conversation()["id"]) == ""
    assert api.runner._git_head("not-a-chat") == ""

    store = ts.TaskStore(services.database)
    run_id = store.begin_run(chat["id"], None, request_text=f"use the key {AWS_KEY} for the upload",
                             options={"git_head": head, "effort": "fast"})
    response = api.get(f"/api/runs/{chat['id']}/run/{run_id}/bundle")
    assert response.status_code == 200, response.text
    bundle = response.json()
    assert bundle["carlegid"] == "diagnostic bundle" and bundle["conversation_id"] == chat["id"]
    assert bundle["secrets_masked"] >= 1 and AWS_KEY not in response.text
    assert bundle["run"]["options"]["git_head"] == head
    assert "attachment" in response.headers.get("content-disposition", "")
    assert api.get(f"/api/runs/{chat['id']}/run/nope/bundle").status_code == 404


def test_the_selection_reasons_reach_the_cards_through_the_evidence_port():
    from engine.agents.review.delivery import test_section
    from engine.agents.review.evidence_port import TurnEvidence, merge_verification
    from engine.coding.verification.evidence import EvidenceLog

    evidence = TurnEvidence()
    merge_verification(evidence, {"test_selection": {"tests/test_app.py": "changed together with src/app.py in 3 commits"},
                                  "impact_status": "passed"})
    assert evidence.test_selection == {"tests/test_app.py": "changed together with src/app.py in 3 commits"}
    assert test_section(evidence)["selection"] == [{"test": "tests/test_app.py",
                                                    "reason": "changed together with src/app.py in 3 commits"}]

    log = EvidenceLog()
    log.test_selection = {"tests/unit/app/test_cli.py": "imports src/cli.py"}
    session = SimpleNamespace(evidence=log)
    log.summary = lambda: {"pre_existing_failures": [], "skipped": []}
    fresh = TurnEvidence()
    try:
        merge_verification(fresh, session)
    except Exception:                                   # the fake session lacks what the rest of the merge reads
        pass
    assert fresh.test_selection == {"tests/unit/app/test_cli.py": "imports src/cli.py"}
