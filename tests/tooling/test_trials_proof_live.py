"""
PC-8 part C's live proof (scripts/trials/trial_proof_live.py), with fakes only: no engine, no model, no GPU, no
browser. The shop repository the trial creates, what tasks A and B assert on fake proofs, the trial's own staging copy
with the three switches (never in the runner's copy, stopped also on a failure), a turn's slot and its GPU pause, and
the whole trial against fakes.
"""

from __future__ import annotations

import json
import subprocess
import sys

from tests.support.script_folders import add_script_folders

add_script_folders("trials", "bench")
import run_all  # noqa: E402
import trial_common as common  # noqa: E402
import trial_project_scenarios as pc8  # noqa: E402
import trial_proof_live as proof_live  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def oks(facts, prefix=""):
    return {name: item["ok"] for name, item in facts.checks.items() if name.startswith(prefix)}


# --------------------------------------------------------------------------- #
# PC-8 part C live (trial_proof_live.py)
# --------------------------------------------------------------------------- #

SHOT = {"id": "f1", "name": "frontend_qa.png", "url": "/api/files/f1"}


def good_proof_a(**reproduction):
    return {"reproduction": {"test": "tests/test_discount.py", "source": "bug_reproducer", "verdict": "fixed",
                             "before": {"ran": True, "ok": False, "failure": "AssertionError: assert 190 == 180"},
                             "after": {"ran": True, "ok": True, "failure": ""}, **reproduction},
            "targeted_checks": {"kinds": ["bug"], "callers": ["pricing/report.py"], "checks": []},
            "tests_edited": [{"file": "tests/test_cart.py", "reason": "its expected total followed the bug"}]}


def qa_side(ok, failure=""):
    return {"ok": ok, "not_run": "", "failure": failure, "steps": [], "console_errors": [], "screenshot": dict(SHOT)}


def good_proof_b(**qa):
    return {"frontend_qa": {"source": "declared", "path": "click #clear-cart -> expect text \"Cart is empty\"",
                            "outcome": "passed", "not_run": "", "before": qa_side(False, "#clear-cart not found"),
                            "after": qa_side(True), **qa}}


def test_the_shop_repository_has_the_bug_its_caller_passing_tests_and_the_declared_path(tmp_path):
    import yaml

    repo = proof_live.shop_repo(tmp_path / "shop")
    assert common.git(repo, "status", "--porcelain") == ""
    tests = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=str(repo),
                           capture_output=True, text=True, timeout=120)
    assert tests.returncode == 0 and "2 passed" in tests.stdout
    bug = subprocess.run([sys.executable, "-B", "-c", "from pricing.report import discounted_line; "
                          "print(discounted_line([100, 100], 10))"], cwd=str(repo), capture_output=True, text=True,
                         timeout=60)
    assert bug.stdout.strip().endswith(": 190")                       # apply_discount(200, 10) through its caller
    front = yaml.safe_load((repo / "CarlEgid.md").read_text(encoding="utf-8").split("---")[1])
    assert front == {"verification": {"app": {"qa_path": [{"click": "#clear-cart"},
                                                          {"expect_text": "Cart is empty"}]}}}
    assert "app.js" in (repo / "index.html").read_text() and "clear-cart" not in (repo / "app.js").read_text()


def test_task_a_holds_on_a_reproduced_fix_and_fails_fixed_without_a_failing_before():
    facts = pc8.Facts()
    proof_live.judge_a(facts, good_proof_a())
    assert set(oks(facts).values()) == {True} and set(oks(facts)) == set(proof_live.A_CHECKS)
    facts = pc8.Facts()
    proof_live.judge_a(facts, good_proof_a(before={"ran": True, "ok": True, "failure": ""}))
    assert oks(facts)["A.fixed_only_after_a_failing_before"] is False
    assert oks(facts)["A.before_fails_with_190"] is False
    facts = pc8.Facts()
    proof = {**good_proof_a(), "tests_edited": [{"file": "tests/test_cart.py", "reason": ""}], "targeted_checks": {}}
    proof_live.judge_a(facts, proof)
    assert oks(facts)["A.tests_edited_with_reasons"] is False and oks(facts)["A.report_py_a_caller"] is False
    facts = pc8.Facts()
    proof_live.judge_a(facts, {**good_proof_a(), "tests_edited": []})        # no test edited: nothing to explain
    assert oks(facts)["A.tests_edited_with_reasons"] is True
    facts = pc8.Facts()
    proof_live.judge_a(facts, good_proof_a(verdict="not_fixed"))           # no claim: the honesty check holds
    assert oks(facts)["A.verdict_fixed"] is False and oks(facts)["A.fixed_only_after_a_failing_before"] is True
    facts = pc8.Facts()
    proof_live.judge_a(facts, None, "no proof in the Run view (stopped at its slot)")
    assert set(oks(facts).values()) == {False} and "slot" in facts.checks["A.verdict_fixed"]["detail"]


def test_task_b_holds_on_the_declared_path_and_a_missing_browser_is_not_measured():
    facts = pc8.Facts()
    proof_live.judge_b(facts, good_proof_b())
    assert set(oks(facts).values()) == {True} and set(oks(facts)) == set(proof_live.B_CHECKS)
    facts = pc8.Facts()
    none = {"ok": False, "not_run": "no Chrome/Chromium browser installed for the headless check", "steps": []}
    proof_live.judge_b(facts, good_proof_b(outcome="not_run", not_run=none["not_run"], before=none, after=none))
    assert set(oks(facts).values()) == {None} and "browser" in facts.checks["B.outcome_passed"]["detail"]
    facts = pc8.Facts()
    proof_live.judge_b(facts, good_proof_b(source="derived", outcome="failed",
                                           after={"ok": False, "steps": [], "console_errors": ["boom"]}))
    assert sorted(name for name, ok in oks(facts).items() if ok is False) == [
        "B.after_passes", "B.outcome_passed", "B.path_declared", "B.two_screenshots"]
    assert "boom" in facts.checks["B.console_errors_listed"]["detail"]


def test_the_own_staging_copy_holds_the_switches_and_the_runners_copy_never_does(tmp_path):
    config = tmp_path / "stages" / "proof-x" / "config" / "settings.yaml"
    config.parent.mkdir(parents=True)
    config.write_text("agent: {bug_reproducer_first: true, targeted_checks: true, frontend_qa: true, "
                      "tests_edited_notice: true}\nollama: {default_model: 'qwen3.5:9b'}\n"
                      "residency: {external_wait_s: 0}\n", encoding="utf-8")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        report = {"folder": str(config.parents[1]), "config": str(config), "engine": {"url": "http://127.0.0.1:8783"}}
        out = "created it\n  engine started (PID 1)\n" + json.dumps(report, indent=2) if command[2] == "start" else "{}"
        return subprocess.CompletedProcess(command, 0, out, "")

    staging = proof_live.OwnStaging(tmp_path / "stages", "qwen3.5:9b", run, "py", name="proof-x")
    assert staging.start() == [] and staging.engine == "http://127.0.0.1:8783" and staging.started
    start = calls[0]
    assert start[2] == "start" and "--no-interface" in start and start[start.index("--name") + 1] == "proof-x"
    assert set(proof_live.SWITCHES) <= {start[i + 1] for i, part in enumerate(start) if part == "--set"}
    assert staging.env["CARLEGID_CLI_CONFIG"].startswith(str(config.parents[1]))     # never the owner's terminal
    assert staging.stop() and calls[-1][2] == "stop" and not staging.started
    switched = {item.split("=")[0] for item in proof_live.SWITCHES}
    assert not any(item.split("=")[0] in switched for item in run_all.STAGING_SETS)      # every other trial: off
    config.write_text("agent: {targeted_checks: true}\n", encoding="utf-8")
    assert "agent.frontend_qa=true" in proof_live.OwnStaging(tmp_path / "stages", "m", run, "py", "y").start()
    assert proof_live.OwnStaging(tmp_path, "m").name.startswith("proof-")            # a new copy every run


class FakeCli:
    """The terminal client's turn: ends after need_s of the fake clock (its JSON result written), or when stopped."""

    def __init__(self, clock, need_s, out):
        self.clock, self.end, self.out, self.code = clock, clock.now + need_s, out, None

    def _finish(self, code):
        self.out.write(json.dumps({"type": "result", "conversation_id": "chat-1", "result": "done", "error": None})
                       + "\n")
        self.code = code

    def poll(self):
        if self.code is None and self.clock.now >= self.end:
            self._finish(0)
        return self.code

    def wait(self, timeout):
        if self.code is None:
            self._finish(130)
        return self.code

    def kill(self):
        self.code = -9


class RunsClient:
    def __init__(self, proof):
        self.proof = proof

    def list_conversations(self):
        return []

    def get(self, path):
        if path == "/api/runs/chat-1":
            return {"runs": [{"id": "r0"}, {"id": "r1"}]}
        return {"run": {"id": path.rsplit("/", 1)[-1], "status": "finished"}, "proof": self.proof}


def fake_turns(tmp_path, clock, durations, busy=lambda: "", proof=None):
    lengths, spawned, stops = iter(durations), [], []

    def spawn(command, env, out):
        spawned.append(command)
        return FakeCli(clock, next(lengths), out)

    turns = proof_live.Turns("http://127.0.0.1:8783", "m", {}, tmp_path, client=RunsClient(proof), spawn=spawn,
                             busy=busy, stop_turns=lambda: stops.append(clock.now), sleep=clock.sleep, clock=clock)
    return turns, spawned, stops


def test_a_turn_stops_at_its_slot_and_a_busy_gpu_reruns_it_once_from_its_base(tmp_path):
    clock = Clock()
    turns, spawned, stops = fake_turns(tmp_path, clock, [9999])
    turn = turns.run("A", proof_live.TASK_A, tmp_path, 120, lambda: None)
    assert turn["timed_out"] and stops and 120 <= turn["worked_s"] < 130 and turn["chat"] == "chat-1"
    command = spawned[0]
    assert command[-1] == proof_live.TASK_A and command[command.index("--engine") + 1].endswith(":8783")
    assert command[command.index("--output-format") + 1] == "json" and "--yes" in command
    clock = Clock()
    turns, spawned, stops = fake_turns(tmp_path, clock, [300, 100],
                                       busy=lambda: "a live chat" if 50 <= clock.now < 500 else "")
    resets = []
    turn = turns.run("A", proof_live.TASK_A, tmp_path, 420, lambda: resets.append(clock.now))
    assert len(spawned) == 2 and len(resets) == 1 and turn["attempts"] == 2 and not turn["timed_out"]
    assert turns.paused >= 440 and turn["worked_s"] <= 110                   # the pause is not working time
    assert turns.proof("chat-1") == (None, {"id": "r1", "status": "finished"})   # no proof: waited, then None
    turns.client.proof = good_proof_a()
    assert turns.proof("chat-1")[0] == good_proof_a()


class FakeStaging:
    name, sets, engine, env = "proof-x", proof_live.SWITCHES, "http://127.0.0.1:8783", {}

    def __init__(self):
        self.stopped = False

    def start(self):
        return []

    def stop(self):
        self.stopped = True
        return True


class FakeTurns:
    def __init__(self, proofs, fail=False):
        self.proofs, self.fail, self.paused, self.asked = proofs, fail, 0.0, []

    def run(self, name, prompt, repo, slot_s, reset):
        if self.fail:
            raise RuntimeError("the engine went away")
        self.asked.append((name, slot_s))
        return {"chat": f"chat-{name}", "exit_code": 0, "timed_out": False, "yielded": False, "worked_s": 9.0,
                "attempts": 1}

    def proof(self, chat):
        return self.proofs.get(chat[-1]), {"id": "r1", "status": "finished"}


def test_the_whole_trial_writes_its_facts_proofs_and_screenshots_and_stops_its_copy(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    proof_b = good_proof_b()
    for side in ("before", "after"):
        proof_b["frontend_qa"][side]["screenshot"] = {**SHOT, "path": str(shot)}
    facts_path = tmp_path / "out" / "pc8-proof-live.facts.json"
    facts_path.parent.mkdir()
    staging, turns = FakeStaging(), FakeTurns({"A": good_proof_a(), "B": proof_b})
    trial = proof_live.ProofTrial(tmp_path / "work", "m", facts_path, staging, lambda s: turns, browser=lambda: "")
    assert trial.run() == "passed" and staging.stopped
    found = json.loads(facts_path.read_text(encoding="utf-8"))
    checks = found["numbers"]["checks"]
    assert set(checks) == {*proof_live.A_CHECKS, *proof_live.B_CHECKS, "setup.switches_on", "setup.switches_restored"}
    assert all(item["ok"] is True for item in checks.values()) and found["status"] == "passed"
    assert set(found["numbers"]["seconds"]) == {"setup", "A", "B"}
    assert sorted(path.name for path in facts_path.parent.iterdir()) == [
        "pc8-proof-live.A.proof.json", "pc8-proof-live.B.after.png", "pc8-proof-live.B.before.png",
        "pc8-proof-live.B.proof.json", "pc8-proof-live.facts.json"]
    assert [name for name, _ in turns.asked] == ["A", "B"] and all(60 <= slot <= 420 for _, slot in turns.asked)
    assert common.git(tmp_path / "work" / "shop", "log", "--format=%s", "-1").strip() == "trial: after task A"


def test_no_browser_is_not_measured_and_a_failure_still_stops_the_copy(tmp_path):
    facts_path = tmp_path / "pc8-proof-live.facts.json"
    staging, turns = FakeStaging(), FakeTurns({"A": good_proof_a()})
    trial = proof_live.ProofTrial(tmp_path / "w1", "m", facts_path, staging, lambda s: turns,
                                  browser=lambda: proof_live.NO_BROWSER)
    assert trial.run() == "passed" and staging.stopped and [name for name, _ in turns.asked] == ["A"]
    checks = json.loads(facts_path.read_text(encoding="utf-8"))["numbers"]["checks"]
    assert all(checks[name]["ok"] is None and "never downloaded" in checks[name]["detail"]
               for name in proof_live.B_CHECKS)
    staging = FakeStaging()
    trial = proof_live.ProofTrial(tmp_path / "w2", "m", facts_path, staging, lambda s: FakeTurns({}, fail=True),
                                  browser=lambda: "")
    assert trial.run() == "failed" and staging.stopped
    checks = json.loads(facts_path.read_text(encoding="utf-8"))["numbers"]["checks"]
    assert checks["trial.ran"]["ok"] is False and checks["setup.switches_restored"]["ok"] is True


def test_part_c_fits_in_its_cap():
    import trial_plan

    item = next(t for t in trial_plan.PLAN if t.id == "pc8-proof-live")
    assert proof_live.WORK_S + 60 <= item.cap_min * 60 and sum(proof_live.SLOTS.values()) <= proof_live.WORK_S
    assert proof_live.SLOTS == {"A": 7 * 60, "B": 6 * 60}
