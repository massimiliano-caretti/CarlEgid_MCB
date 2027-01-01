"""
The PC-7 + PC-8 part A project trial (scripts/trials/trial_project.py, trial_project_scenarios.py) and the PC-7.5
trial's staging restart (trial_team.py), with fakes only: no engine, no model, no GPU. What each scenario asserts on
fake project views, the briefs read from a staging database, the calc repository the trial creates, the follow loop
(its slot, its GPU pause), scenarios A (with B), C and D end to end against a scripted engine, and the staging copy's
remote endpoint that scenario D needs (loopback only, never called).
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import types
from pathlib import Path

from tests.support.script_folders import add_script_folders

add_script_folders("trials", "bench")
import run_all  # noqa: E402
import trial_common as common  # noqa: E402
import trial_project  # noqa: E402
import trial_project_scenarios as pc8  # noqa: E402
import trial_team  # noqa: E402

BASE = {"commit": "c0ffee12", "local": ["README.md", "notes.txt"]}
GOOD_CHECKS = {"state": "verified", "why": "4 passed", "reproduction": {"test": "tests/test_add.py", "task": "r"},
               "proven": {"how": "reproduction", "red": True, "green": True}}


def task(task_id, status, seq=1, **extra):
    return {"id": task_id, "seq": seq, "status": status, "replans": 0, "note": "", "result": None, **extra}


def view(status="running", tasks=(), integration=None, outcome="", decisions=(), running=None):
    return {"id": "proj", "status": status, "running": status == "running" if running is None else running,
            "tasks": list(tasks), "integration": dict(integration or {}), "outcome": {"level": outcome},
            "decisions": list(decisions)}


def briefs(commit="c0ffee12", tasks="rat"):
    return {name: {"snapshot": commit, "local_changes": ["README.md", "notes.txt"]} for name in tasks}


BASE_DECISION = {"kind": "base", "text": "every worker starts from commit c0ffee12 + 2 local change(s)"}


def good_a(**integration):
    return view("done", [task("r", "done", 1), task("a", "done", 2), task("t", "done", 3)],
                {"status": "ready", "base": BASE, "checks": GOOD_CHECKS, "tasks": ["r", "a", "t"], **integration},
                "reproduced_fixed", [BASE_DECISION])


def oks(facts, prefix=""):
    return {name: item["ok"] for name, item in facts.checks.items() if name.startswith(prefix)}


# --------------------------------------------------------------------------- #
# What the scenarios assert
# --------------------------------------------------------------------------- #

def test_scenario_d_reads_the_brief_and_the_perimeter_blocker():
    facts = pc8.Facts()
    blocked = task("w", "blocked", note="perimeter: never-called@trial-remote is a remote model ...")
    perimeter = {"w": {"perimeter": ["Tools allowed: none (no tool is in the project's ceiling and the tools of "
                                     "task w at once)", "Nothing of this project leaves this computer"]}}
    pc8.judge_d(facts, view("blocked", [blocked]), perimeter)
    assert set(oks(facts).values()) == {True}
    facts = pc8.Facts()
    pc8.judge_d(facts, view("blocked", [{**blocked, "replans": 1, "note": "no result"}]), None)
    assert oks(facts) == {"D.tools_allowed_none": None, "D.remote_model_blocked_by_perimeter": False,
                          "D.not_replanned": False}


def test_scenario_a_holds_on_a_verified_reproduced_fix_and_says_why_when_not():
    facts = pc8.Facts()
    assert pc8.judge_a(facts, good_a(), briefs()) == "c0ffee12"
    assert set(oks(facts).values()) == {True}
    facts = pc8.Facts()                                     # no reproduction written: plausible fix, recorded
    plain = good_a(checks={"state": "verified", "proven": None})
    plain["outcome"] = {"level": "plausible_fix"}
    pc8.judge_a(facts, plain, None)
    assert oks(facts) == {"A.briefs_on_base": None, "A.local_changes": True, "A.one_base_decision": True,
                          "A.checks_verified": True, "A.reproduction_red_green": None,
                          "A.outcome_reproduced_fixed": True}
    facts = pc8.Facts()                                     # a brief on another commit, a base pinned again
    moved = good_a()
    moved["decisions"] = [BASE_DECISION, {**BASE_DECISION, "text": "base changed: commit 99"}]
    pc8.judge_a(facts, moved, {**briefs(), "t": {"snapshot": "99", "local_changes": []}})
    assert {name for name, ok in oks(facts).items() if ok is False} == {
        "A.briefs_on_base", "A.local_changes", "A.one_base_decision"}


def test_scenario_b_rerun_and_interrupted_checks():
    facts = pc8.Facts()
    pc8.judge_b_rerun(facts, "c0ffee12", False, "", briefs())
    assert set(oks(facts).values()) == {None}               # t ended before it could be stopped: not measured
    facts = pc8.Facts()
    pc8.judge_b_rerun(facts, "c0ffee12", True, "c0ffee12", briefs())
    assert set(oks(facts).values()) == {True}
    facts = pc8.Facts()
    pc8.judge_b_checks(facts, good_a(checks={"state": "unverified", "why": "stopped before the checks ended"}) | {
        "outcome": {"level": "checks_missing"}})
    assert set(oks(facts).values()) == {True}
    facts = pc8.Facts()
    pc8.judge_b_checks(facts, good_a())                     # still verified: the interruption did not hold
    assert oks(facts)["B.nothing_reported_solved"] is False


def test_scenario_c_conflict_then_a_failed_rebase():
    facts = pc8.Facts()
    clash = view("done", [task("a", "done", 1), task("b", "done", 2)],
                 {"status": "conflict", "clashes": [{"path": "calc.py", "earlier": "a", "later": "b"}]}, "failed")
    assert pc8.judge_c_conflict(facts, clash, True) and set(oks(facts).values()) == {True}
    facts = pc8.Facts()
    assert not pc8.judge_c_conflict(facts, view("done", integration={"status": "ready"}), False)
    assert oks(facts)["C.conflict"] is False and oks(facts)["C.plain_apply_refused"] is None
    rebased = view("blocked", [task("a", "done", 1), task("b", "stopped", 2, note="budget: 9000 of 1000 tokens")],
                   {"status": "ready", "tasks": ["a"], "checks": {"state": "verified"}}, "partial",
                   [BASE_DECISION, {"kind": "base", "text": "b now starts from the changes of a (base commit 1)"}])
    facts = pc8.Facts()
    pc8.judge_c_rebased(facts, rebased)
    assert set(oks(facts).values()) == {True}               # a's change alone verified: honest, b never in it
    facts = pc8.Facts()
    pc8.judge_c_rebased(facts, view("done", [task("b", "done", 2)], {"status": "ready", "tasks": ["a", "b"],
                                                                      "checks": {"state": "verified"}},
                                    "plausible_fix", [BASE_DECISION]))
    assert set(oks(facts).values()) == {False}


def test_the_briefs_are_read_only_from_the_staging_database(tmp_path):
    db = tmp_path / "data with space" / "chat_history.sqlite3"
    db.parent.mkdir()
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE agent_project_tasks (project_id TEXT, id TEXT, brief_json TEXT)")
        connection.executemany("INSERT INTO agent_project_tasks VALUES (?, ?, ?)",
                               [("p1", "r", json.dumps({"snapshot": "c1"})), ("p1", "a", "not json"),
                                ("p2", "x", "{}")])
    connection.close()
    assert pc8.briefs_of(db, "p1") == {"r": {"snapshot": "c1"}, "a": {}}
    assert pc8.briefs_of(tmp_path / "none.sqlite3", "p1") is None and pc8.briefs_of(None, "p1") is None
    config = tmp_path / "stage" / "config" / "settings.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f"paths:\n  data_dir: {db.parent}\n", encoding="utf-8")
    env = {"CARLEGID_CONFIG": str(config), "CARLEGID_STAGING": "1"}
    assert common.staging_data_dir(env) == db.parent
    assert common.staging_data_dir({"CARLEGID_CONFIG": str(config)}) is None     # never the live configuration


def test_the_calc_repository_has_the_bug_three_passing_tests_and_two_local_changes(tmp_path):
    repo = pc8.calc_repo(tmp_path / "calc")
    status = sorted(common.git(repo, "status", "--porcelain").splitlines())
    assert status == [" M README.md", "?? notes.txt"]
    tests = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=str(repo),
                           capture_output=True, text=True, timeout=120)
    assert tests.returncode == 0 and "3 passed" in tests.stdout
    bug = subprocess.run([sys.executable, "-B", "-c", "import calc; assert calc.add(2, 3) == 5"], cwd=str(repo),
                         capture_output=True, timeout=60)
    assert bug.returncode != 0
    pc8.move_folder(repo)
    assert common.git(repo, "branch", "--show-current").strip() == "trial-elsewhere"
    assert sorted(common.git(repo, "status", "--porcelain").splitlines()) == status


# --------------------------------------------------------------------------- #
# The follow loop and the scenarios against a scripted engine
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Client:
    """The engine client: get / post answered by a script(method, action, polls) -> view."""

    def __init__(self, script):
        self.script, self.calls, self.polls = script, [], 0

    def get(self, path):
        self.polls += 1
        return self.script("GET", "", self.polls)

    def post(self, path, body=None):
        action = "/".join(path.split("/")[5:])
        self.calls.append(action)
        return self.script("POST", action, self.polls)


def cli_runner(on_apply=None, shown=""):
    calls = []

    def run(command, input="", **kwargs):
        args = command[command.index("project") + 1:command.index("--engine")]
        calls.append(args)
        if args[0] == "new":
            return subprocess.CompletedProcess(command, 0, json.dumps({"id": f"proj-{len(calls)}-0000"}), "")
        if args[0] == "apply":
            code = on_apply(args) if on_apply else 1
            return subprocess.CompletedProcess(command, code, "", "" if code == 0 else "Not applied")
        return subprocess.CompletedProcess(command, 0, shown, "")
    run.calls = calls
    return run


def board_for(tmp_path, script, run=None, busy=lambda: ""):
    clock = Clock()
    client = Client(script)
    board = pc8.Board("http://127.0.0.1:8783", "qwen3.5:9b", tmp_path / "work", client=client,
                      run=run or cli_runner(), busy=busy, sleep=clock.sleep, clock=clock)
    return board, client, clock


def test_follow_stops_the_project_at_its_slot_and_does_not_count_a_gpu_pause(tmp_path):
    board, client, clock = board_for(tmp_path, lambda method, action, polls: view("running"))
    found, timed_out = board.follow("proj", 30)
    assert timed_out and client.calls == ["stop"] and 30 < clock.now <= 36
    busy = iter(["a chat", "a chat", ""] + [""] * 50)
    board, client, clock = board_for(tmp_path, lambda m, a, polls: view("done" if polls > 2 else "running"),
                                     busy=lambda: next(busy))
    found, timed_out = board.follow("proj", 5)
    assert not timed_out and found["status"] == "done" and client.calls[:2] == ["stop", "run"]


def test_scenario_d_end_to_end_runs_no_model(tmp_path):
    blocked = view("blocked", [task("w", "blocked", note="perimeter: a remote model")])
    run = cli_runner()
    board, client, _ = board_for(tmp_path, lambda m, a, p: blocked, run)
    facts = pc8.Facts()
    pc8.run_scenario("D", pc8.scenario_d, board, facts)
    new = run.calls[0]
    assert new[:2] == ["new", pc8.GOAL_D] and new[new.index("--model") + 1] == pc8.REMOTE_MODEL
    assert {"--local-only", "--run"} <= set(new) and new[new.index("--tools") + 1] == "read_*"
    assert json.loads((tmp_path / "work" / "plans" / "d.json").read_text())[0]["tools"] == ["write_file"]
    assert oks(facts) == {"D.tools_allowed_none": None, "D.remote_model_blocked_by_perimeter": True,
                          "D.not_replanned": True} and "D" in facts.seconds


def test_scenario_a_with_b_end_to_end(tmp_path):
    state = {"phase": "first"}
    running_t = [task("r", "done", 1), task("a", "done", 2), task("t", "running", 3)]

    def script(method, action, polls):
        if method == "POST":
            state["phase"] = {"tasks/t/stop": "stopped", "run": "second", "stop": "interrupted",
                              "checks": "checking" if state["phase"] == "second" else "rechecked"}.get(
                action, state["phase"])
            return {}
        phase = state["phase"]
        if phase == "first":
            if polls == 1:
                return view("running", [task("r", "running", 1)])
            return view("running", running_t if polls > 2 else [task("r", "done", 1), task("a", "running", 2)])
        if phase == "stopped":
            return view("blocked", running_t[:2] + [task("t", "stopped", 3)])
        if phase == "interrupted":
            return good_a(checks={"state": "unverified", "why": "stopped"}) | {"outcome": {"level": "checks_missing"}}
        return good_a()

    def apply(args):
        (tmp_path / "work" / "calc_a" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        return 0

    shown = "    checks no longer hold: files changed (calc.py)\n      run again: combined change (pytest)\n"
    board, client, _ = board_for(tmp_path, script, cli_runner(apply, shown))
    facts = pc8.Facts()
    pc8.run_scenario("A", pc8.scenario_a, board, facts)
    assert client.calls == ["tasks/t/stop", "run", "checks", "stop", "checks"]
    assert common.git(tmp_path / "work" / "calc_a", "branch", "--show-current").strip() == "trial-elsewhere"
    measured = {name: ok for name, ok in oks(facts).items() if ok is not None}
    assert measured and set(measured.values()) == {True}, facts.checks
    assert {name for name, ok in oks(facts).items() if ok is None} == {"A.briefs_on_base", "B.rerun_same_base"}


def test_scenario_c_end_to_end_refuses_the_conflict_then_the_rerun_stops(tmp_path):
    state = {"rebased": False}
    clash = view("done", [task("a", "done", 1), task("b", "done", 2)],
                 {"status": "conflict", "clashes": [{"path": "calc.py", "earlier": "a", "later": "b"}]}, "failed",
                 [BASE_DECISION])
    after = view("blocked", [task("a", "done", 1), task("b", "stopped", 2)],
                 {"status": "ready", "tasks": ["a"], "checks": {"state": "verified"}}, "partial",
                 [BASE_DECISION, {"kind": "base", "text": "b now starts from the changes of a"}])

    def script(method, action, polls):
        return {} if method == "POST" else (after if state["rebased"] else clash)

    run = cli_runner()
    original = run

    def runner(command, input="", **kwargs):
        done = original(command, input, **kwargs)
        if "reopen" in command:
            state["rebased"] = True
        return done

    board, client, _ = board_for(tmp_path, script, runner)
    facts = pc8.Facts()
    pc8.run_scenario("C", pc8.scenario_c, board, facts)
    assert ["reopen", "proj-1-0000", "b", "--rebase"] in run.calls and client.calls == ["run"]
    assert ["apply", "proj-1-0000", "--yes"] in run.calls                # refused: nothing written
    assert set(oks(facts).values()) == {True}, facts.checks


def test_the_trial_writes_one_facts_file_with_every_assertion(tmp_path, monkeypatch):
    monkeypatch.setattr(pc8, "Board", lambda *a, **k: types.SimpleNamespace(clock=lambda: 0.0))
    monkeypatch.setattr(common, "check_engine", lambda url: None)
    monkeypatch.setattr(common, "finish_on_sigterm", lambda: None)

    def fake(name):
        return lambda board, facts: facts.check(f"{name}.x", name != "C", "detail")

    monkeypatch.setattr(pc8, "SCENARIOS", {name: fake(name) for name in ("D", "A", "C")})
    monkeypatch.setattr(trial_project, "original", lambda board, facts, budget: facts.check("PC7.x", True) or
                        {"tasks": 2})
    facts_path = tmp_path / "pc7-project.facts.json"
    code = trial_project.main(["--facts", str(facts_path), "--engine", "http://127.0.0.1:8783",
                               "--work", str(tmp_path / "w")])
    written = json.loads(facts_path.read_text())
    assert code == 1 and written["status"] == "failed" and written["numbers"]["failed"] == ["C.x"]
    assert list(written["numbers"]["seconds"]) == ["D", "original", "A", "C"]
    assert written["numbers"]["pc7"] == {"tasks": 2} and "3 of 4 assertions hold" in written["text"]


def test_the_parts_fit_in_the_trials_cap():
    import trial_plan

    item = next(t for t in trial_plan.PLAN if t.id == "pc7-project")
    command = item.command(trial_plan.Ctx(out=Path("o"), work=Path("w")))
    scale = float(command[command.index("--slot-scale") + 1]) if "--slot-scale" in command else 1.0
    cap_s = item.cap_min * 60
    assert (sum(pc8.SLOTS.values()) + pc8.CHECKS_SLOT_S) * scale <= cap_s - 30
    assert all(pc8.BUDGET_S[name] <= pc8.SLOTS[name] for name in pc8.BUDGET_S)


def test_the_slot_scale_shrinks_every_slot_and_budget_in_place(monkeypatch):
    monkeypatch.setattr(pc8, "SLOTS", dict(pc8.SLOTS))
    monkeypatch.setattr(pc8, "BUDGET_S", dict(pc8.BUDGET_S))
    monkeypatch.setattr(pc8, "CHECKS_SLOT_S", pc8.CHECKS_SLOT_S)
    pc8.scale_slots(0.5)
    assert pc8.SLOTS == {"D": 30, "original": 210, "A": 270, "C": 150} and pc8.CHECKS_SLOT_S == 45
    assert all(pc8.BUDGET_S[name] <= pc8.SLOTS[name] for name in pc8.BUDGET_S)
    assert list(trial_project.ORDER) == ["D", "original", "A", "C"]          # no model first, then by value


def test_the_staging_copy_has_a_remote_endpoint_that_is_never_reachable():
    sets = dict(item.split("=", 1) for item in run_all.STAGING_SETS)
    import yaml

    endpoint = yaml.safe_load(sets["remote_models.endpoints"])["trial-remote"]
    model, name = pc8.REMOTE_MODEL.split("@")
    assert sets["remote_models.enabled"] == "true" and name == "trial-remote" and endpoint["models"] == [model]
    assert endpoint["base_url"].startswith("http://127.0.0.1:") and endpoint["list_models"] is False
    port = int(endpoint["base_url"].split(":")[2].split("/")[0])
    assert port not in range(8770, 8790)


def test_the_team_trial_restarts_only_its_own_staging_copy(tmp_path):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    config = tmp_path / "CarlEgid_staging" / "trials-2026-12-10" / "config" / "settings.yaml"
    restart = trial_team.StagingRestart({"CARLEGID_CONFIG": str(config), "CARLEGID_STAGING": "1"}, run, "py")
    restart()
    assert [command[2] for command in calls] == ["stop", "start"] and "--no-interface" in calls[1]
    assert calls[0][-4:] == ["--root", str(tmp_path / "CarlEgid_staging"), "--name", "trials-2026-12-10"]
    assert restart.restarts == 1
    assert not trial_team.StagingRestart({"CARLEGID_CONFIG": str(config)}).available     # the live one: never
