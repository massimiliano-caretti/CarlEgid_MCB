"""
The coding bench against OpenHands, safe by day (docs/BENCH_OPENHANDS.md "The same daytime pause on every arm";
scripts/bench/live_chat_guard.py): before every task of every arm it waits while the live CarlEgid has a chat running
or another program asks Ollama, then for QUIET_S with nothing; a task they overlap is disturbed, run again once, and
disturbed again it is "not measured", never a failure or a pass; the totals read resolved / measured; a stopped run
resumes without running the measured tasks again. Fakes only: no engine, no Ollama, no Docker, no clock.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx

from engine.llm.residency.ollama_clients import Client
from tests.support.script_folders import add_script_folders

add_script_folders("bench", "trials")
import live_chat_guard as guard_module  # noqa: E402
from live_chat_guard import (  # noqa: E402
    DISTURBED_RERUNS, NOT_MEASURED, OWNER_PAUSE, QUIET_S, LiveChatGuard, NoGuard, bench_guard, foreign_activity,
    live_chats, ollama_clients, port_owners, rerun_yielded, superseded)

oh = importlib.import_module("openhands_runs")
campaign = importlib.import_module("coding_vs_openhands")
state_module = importlib.import_module("coding_vs_openhands_state")
arm_reuse = importlib.import_module("tests.tooling.test_bench_arm_reuse")

OLLAMA = "http://127.0.0.1:11434"


class Clock:
    """A clock that moves only when the guard sleeps."""
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _guard(chats, clock: Clock, quiet_s: float = QUIET_S, poll_s: float = 5.0) -> LiveChatGuard:
    return LiveChatGuard(chats=chats, quiet_s=quiet_s, poll_s=poll_s, sleep=clock.sleep, clock=clock,
                         log=lambda text: None)


# --------------------------------------------------------------------------- #
# The signals: the live chats and the other programs asking Ollama
# --------------------------------------------------------------------------- #

def test_the_activity_is_the_live_chats_then_the_other_programs_asking_ollama():
    seen = []
    act = foreign_activity(OLLAMA, (8783,), chats=lambda: ["c1", OWNER_PAUSE], quiet=lambda: False,
                           clients=lambda url, own: seen.append((url, own)) or ["gui (pid 7) is asking Ollama something"])
    assert act() == ["chat c1 on the live CarlEgid", "the owner's pause of the trials",
                     "gui (pid 7) is asking Ollama something"]
    assert seen == [(OLLAMA, (8783,))]

    def never(*args):
        raise AssertionError("Ollama is not watched without its URL")
    assert foreign_activity("", chats=lambda: [], clients=never)() == []


def test_the_quiet_live_carlegid_s_own_looks_at_ollama_are_no_activity_its_chats_still_are():
    """Live 2026-12-23: the live CarlEgid, quiet for the trials, kept taking quick looks at Ollama (slowed while the
    arm's model loaded) and stopped measured tasks. Quiet, its process is never another program; its chats count."""
    seen = []
    quiet = foreign_activity(OLLAMA, (8783,), chats=lambda: ["c1"], quiet=lambda: True,
                             clients=lambda url, own: seen.append(own) or [])
    assert quiet() == ["chat c1 on the live CarlEgid"] and seen[-1] == (8783, 8780, 8781)
    busy = foreign_activity(OLLAMA, (8783,), chats=lambda: [], quiet=lambda: False,
                            clients=lambda url, own: seen.append(own) or [])
    assert busy() == [] and seen[-1] == (8783,)                    # not quiet: its requests may be model work
    assert guard_module.live_quiet(["http://x"], get=lambda url: {"on": True}) is True
    assert guard_module.live_quiet(["http://x"], get=lambda url: (_ for _ in ()).throw(OSError())) is False


def test_a_stopped_live_engine_is_no_chat_not_an_error():
    def refused(url: str) -> dict:
        raise OSError("connection refused")
    act = foreign_activity("", chats=lambda: live_chats(["https://127.0.0.1:8780", "http://127.0.0.1:8780"],
                                                        get=refused))
    assert act() == []


def test_the_arm_s_own_engine_is_never_foreign_and_an_unknown_answer_is_quiet():
    clients = [Client(7, "gui"), Client(42, "staging engine")]
    owners = {(8783,): {42}}
    assert ollama_clients(OLLAMA, (8783,), probe=lambda url: clients, owners=lambda ports: owners.get(ports, set()),
                          sleep=lambda s: None) == ["gui (pid 7) is asking Ollama something"]
    assert len(ollama_clients(OLLAMA, probe=lambda url: clients, owners=lambda ports: {42},
                              sleep=lambda s: None)) == 2                                    # nothing own
    assert ollama_clients(OLLAMA, probe=lambda url: None) == []                  # cannot be told: quiet
    assert ollama_clients("", probe=lambda url: [Client(1, "x")]) == []           # no Ollama known
    assert port_owners(()) == set()


def test_a_quick_look_at_ollama_is_no_activity_a_lasting_request_is():
    """Live 2026-12-23: the coding rematch waited 35 minutes for 60 quiet seconds, because the live CarlEgid and
    another app kept taking quick looks at Ollama. A request counts only when it is still there CONFIRM_S later."""
    waited = []
    looks = iter([[Client(7, "gui"), Client(8, "poller")], [Client(7, "gui")]])
    assert ollama_clients(OLLAMA, probe=lambda url: next(looks), sleep=waited.append) == \
        ["gui (pid 7) is asking Ollama something"]                               # the poller had already gone
    assert waited == [guard_module.CONFIRM_S]
    assert ollama_clients(OLLAMA, probe=lambda url: [], sleep=waited.append) == [] and len(waited) == 1   # quiet: 1 look


def test_the_bench_s_own_staging_engines_are_never_foreign(monkeypatch):
    monkeypatch.setenv("CARLEGID_LIVE_ENGINE", "https://127.0.0.1:8780")
    asked = []
    monkeypatch.setattr(guard_module, "foreign_activity", lambda url, ports: asked.append((url, ports)) or list)
    bench_guard("", ollama=OLLAMA, poll_s=3600, own_ports=guard_module.STAGING_PORTS).close()
    assert asked == [(OLLAMA, (8783, 8784, 8785))]


def test_the_campaign_s_start_check_names_the_clients_the_same_way():
    lines: list[str] = []
    busy = iter([[Client(7, "gui"), Client(8, "judge.py")], [Client(7, "gui"), Client(8, "judge.py")], []])
    assert campaign.ollama_quiet(60, lines.append, poll_s=0, probe=lambda url: next(busy))
    assert lines == ["waiting: gui (pid 7) is asking Ollama something, judge.py (pid 8) is asking Ollama something"]


def test_a_daytime_bench_guard_watches_ollama_beside_the_live_chats(monkeypatch):
    monkeypatch.setenv("CARLEGID_LIVE_ENGINE", "https://127.0.0.1:8780")
    asked = []
    monkeypatch.setattr(guard_module, "foreign_activity", lambda url, ports: asked.append((url, ports)) or list)
    guard = bench_guard("https://127.0.0.1:8783", ollama=OLLAMA, quiet_s=QUIET_S, poll_s=3600)
    try:
        assert isinstance(guard, LiveChatGuard) and guard.quiet_s == QUIET_S and guard.staging.endswith(":8783")
        assert asked == [(OLLAMA, (8783,))]                                         # the staging engine is the arm's
    finally:
        guard.close()
    minimal = bench_guard("", ollama=OLLAMA, poll_s=3600)                           # the minimal loop: no own port
    minimal.close()
    assert asked[-1] == (OLLAMA, ())
    plain = bench_guard("https://127.0.0.1:8783", poll_s=3600)                      # the other benches: as before
    plain.close()
    assert plain.chats is guard_module.live_chats and plain.quiet_s == 0.0 and len(asked) == 2


# --------------------------------------------------------------------------- #
# The wait before a task, the watch during it
# --------------------------------------------------------------------------- #

def test_the_wait_lasts_until_quiet_s_after_the_last_activity_and_is_recorded():
    clock = Clock()
    guard = _guard(lambda: ["chat c1 on the live CarlEgid"] if clock.t < 30 else [], clock)
    pause = guard.task_started()
    assert clock.t == 25 + QUIET_S and pause == 25 + QUIET_S                        # last seen at 25 s
    assert guard.summary()["pauses"] == 1 and guard.pauses[0]["seen"] == ["chat c1 on the live CarlEgid"]
    guard.row_fields(pause)
    assert guard.task_started() == 0.0 and clock.t == 25 + QUIET_S                  # quiet: no wait, no pause
    assert guard.summary()["pauses"] == 1


def test_activity_seen_during_a_task_still_needs_its_quiet_before_the_next():
    clock, active = Clock(), [["gui (pid 7) is asking Ollama something"]]
    guard = _guard(lambda: active[0], clock)
    clock.t = 100.0
    active[0] = []
    guard.task_started()
    active[0] = ["gui (pid 7) is asking Ollama something"]
    assert guard.check() and guard.run_disturbed                                   # the watcher's poll mid-task
    active[0] = []
    fields = guard.row_fields(0.0)
    assert fields["disturbed_by"] == ["gui (pid 7) is asking Ollama something"] and not guard.run_disturbed
    clock.t = 110.0                                                                 # 10 s later: 50 s still to wait
    assert guard.task_started() == 50.0 and clock.t == 160.0


def test_a_disturbed_task_runs_again_once_then_is_not_measured_never_failed():
    clock, events = Clock(), []
    guard = _guard(lambda: events.pop(0) if events else [], clock)
    rows: list[dict] = []
    for attempt, rerun in rerun_yielded([1], rows, most=DISTURBED_RERUNS):
        pause = guard.task_started()
        events.append(["chat c9 on the live CarlEgid"])                             # overlaps every try
        rows.append({"passed": False, **guard.row_fields(pause, last_try=rerun >= DISTURBED_RERUNS)})
    assert len(rows) == 1 + DISTURBED_RERUNS == 2
    first, last = rows
    assert first["skipped"].endswith("run again") and "not_measured" not in first and superseded(first)
    assert last["not_measured"] == "disturbed" and last["skipped"].startswith(NOT_MEASURED)
    assert "shared the GPU" in last["skipped"] and not superseded(last)
    assert rows[1]["live_pause_s"] == QUIET_S                                     # the rerun waited for quiet
    bench = importlib.import_module("run_coding_bench")
    assert bench.disturbance_lines(rows) == [
        "DISTURBED: 1 attempt(s) overlapped by a live chat or another program, run again (kept in results.jsonl, "
        "never counted)", "NOT MEASURED: 1 task(s) disturbed on every try (not passed, not failed)"]
    assert bench.disturbance_lines([{"passed": True}]) == []


def test_a_rerun_that_is_quiet_is_measured():
    clock, events = Clock(), [[], ["chat c1 on the live CarlEgid"]]                # the first try's end only
    guard = _guard(lambda: events.pop(0) if events else [], clock)
    rows: list[dict] = []
    for _, rerun in rerun_yielded([1], rows, most=DISTURBED_RERUNS):
        pause = guard.task_started()
        rows.append({"passed": True, **guard.row_fields(pause, last_try=rerun >= DISTURBED_RERUNS)})
    assert [bool(row.get("live_yielded")) for row in rows] == [True, False] and "skipped" not in rows[1]


def test_no_guard_keeps_the_same_calls():
    assert NoGuard().row_fields(0.0, last_try=True) == {} and NoGuard().run_disturbed is False


def test_the_campaign_s_bench_never_pauses_the_child_itself(tmp_path):
    """The campaign passes no LiveChats to run_bench: run_coding_bench.py's own guard waits for quiet before each
    task (a SIGSTOP before it would hide the activity from that guard and skip the quiet period)."""
    staging_ab = importlib.import_module("coding_staging_ab")
    script = "print('--> v2/19', flush=True); print('done', flush=True)"
    lines: list[str] = []
    assert staging_ab.run_bench([sys.executable, "-c", script], tmp_path, None, None, 60, tmp_path / "b.log",
                                lines.append) == 0
    assert lines == ["--> v2/19", "done"]


# --------------------------------------------------------------------------- #
# OpenHands' arm: the same rule
# --------------------------------------------------------------------------- #

def test_a_disturbed_openhands_conversation_is_paused_at_once_and_not_snapshotted():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        paused = any(call.endswith("/pause") for call in seen)
        return httpx.Response(200, json={"execution_status": "paused" if paused else "running"})
    api = oh.Api("http://oh", "k", httpx.Client(transport=httpx.MockTransport(handler)))
    snapshots = []
    reason, _ = oh.wait_conversation(api, "c1", 600, 0, sleep=lambda _: None, clock=lambda: 10,
                                     on_cap=lambda: snapshots.append(1), disturbed=lambda: True)
    assert reason == "disturbed" and "POST /api/conversations/c1/pause" in seen and snapshots == []


def _openhands_world(monkeypatch, tmp_path, disturb_every_try: bool):
    clock, events, order = Clock(), [], []
    guard = _guard(lambda: events.pop(0) if events else [], clock)
    real_started = guard.task_started

    def task_started() -> float:
        order.append("wait")
        return real_started()

    def run_task(api, task, projects, meta_dir, **kwargs):
        order.append("task")
        assert kwargs["disturbed"]() is False                                       # wired to the guard
        if disturb_every_try or order.count("task") == 1:
            events.append(["chat c1 on the live CarlEgid"])
        return {"id": task.id, "task": task.key, "stop_reason": "finished", "seconds": 42.0}

    guard.task_started = task_started
    monkeypatch.setattr(oh, "run_task", run_task)
    tasks = campaign.load_tasks("v2", ["11_failing_test_slug"])
    meta_dir = tmp_path / "openhands" / "openhands_meta"
    metas = oh.run_tasks(tasks, api=None, projects=tmp_path / "p", meta_dir=meta_dir, model="m", llm_base="b",
                         container="", log=lambda text: None, guard=guard, reruns=DISTURBED_RERUNS)
    attempts = [json.loads(line) for line in (meta_dir.parent / oh.ATTEMPTS).read_text().splitlines()]
    final = json.loads((meta_dir / "11_failing_test_slug.json").read_text())
    return metas, attempts, final, order


def test_openhands_waits_for_quiet_before_its_budget_starts_and_reruns_a_disturbed_task(monkeypatch, tmp_path):
    metas, attempts, final, order = _openhands_world(monkeypatch, tmp_path, disturb_every_try=False)
    assert order == ["wait", "task", "wait", "task"]                              # the wait is never in the budget
    assert [a["attempt"] for a in attempts] == [1, 2] and attempts[0]["live_yielded"]    # the raw log keeps both
    assert "live_yielded" not in final and final["live_pause_s"] == QUIET_S
    assert oh.measured(metas) == ["11_failing_test_slug"]


def test_openhands_disturbed_on_every_try_is_not_measured_and_not_graded(monkeypatch, tmp_path):
    metas, attempts, final, _ = _openhands_world(monkeypatch, tmp_path, disturb_every_try=True)
    assert len(attempts) == 2 and final["not_measured"] == "disturbed" and oh.measured(metas) == []


# --------------------------------------------------------------------------- #
# Reports: resolved / measured, the tasks not measured beside
# --------------------------------------------------------------------------- #

def test_not_measured_is_never_zero_and_never_a_pass(tmp_path):
    results = tmp_path / "results.jsonl"
    rows = [{"label": "r-carlegid", "id": "a", "passed": True, "seconds": 10},
            {"label": "r-carlegid", "id": "b", "passed": False, "seconds": 0, "live_yielded": True,
             "skipped": "a live chat ...: run again"},
            {"label": "r-carlegid", "id": "b", "passed": False, "seconds": 0, "live_yielded": True,
             "not_measured": "disturbed", "skipped": NOT_MEASURED},
            {"label": "r-openhands", "id": "a", "passed": False, "seconds": 0},
            {"label": "r-openhands", "id": "b", "passed": True, "seconds": 0}]
    results.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    merged = campaign.merged_rows(results, "r", tmp_path / "meta")
    done = ["a", "b"]
    assert set(merged["carlegid"]) == {"a"}
    assert campaign.totals(merged, done) == {"carlegid": {"resolved": 1, "measured": 1, "not_measured": 1},
                                             "openhands": {"resolved": 1, "measured": 2, "not_measured": 0}}
    assert campaign.format_totals(campaign.totals(merged, done)) == \
        "carlegid 1/1 resolved, 1 not measured; openhands 1/2 resolved"
    assert campaign.per_task(merged, done)["b"] == {"carlegid": None, "openhands": True}
    assert campaign.compare(merged, done, 0.95)["resolved"]["n"] == 1             # paired on the measured task only
    described = campaign.descriptive(merged, done)
    assert described["carlegid"]["not_measured"] == 1 and described["openhands"]["not_measured"] == 0
    nothing = campaign.totals({"carlegid": {}}, done)["carlegid"]
    assert nothing == {"resolved": None, "measured": 0, "not_measured": 2}
    assert campaign.format_totals({"carlegid": nothing}) == "carlegid -/0 resolved, 2 not measured"


def test_the_trial_says_how_many_tasks_were_not_measured():
    pilot = importlib.import_module("trial_openhands")
    text = pilot.summary_text({"carlegid": {"tasks": 3, "resolved": 2, "not_measured": 1, "seconds_median": 200.0},
                               "openhands": {"tasks": 4, "resolved": 1, "not_measured": 0, "seconds_median": 100.0}},
                              {})
    assert "carlegid 2/3 resolved, 1 not measured" in text and "openhands 1/4 resolved, median" in text


# --------------------------------------------------------------------------- #
# The campaign end to end (fakes), and its resume
# --------------------------------------------------------------------------- #

def _world(monkeypatch, tmp_path, carlegid_not_measured=(), openhands_not_measured=()):
    """test_bench_arm_reuse's fake world; the CarlEgid bench and OpenHands leave the given tasks not measured."""
    plan = arm_reuse._cut("ca0-rematch")
    order = plan["stopping"]["task_order"]
    seen = arm_reuse._fake_world(monkeypatch, tmp_path, {"order": order, "carlegid": [True, True],
                                                         "openhands": [False, True]})
    calls: dict[str, list] = {"carlegid": [], "graded": []}

    def run_bench(command, *args, **kwargs):
        tasks = command[command.index("--suite") + 2:command.index("--results-dir")]
        calls["carlegid"].append(tasks)
        assert args[2] is None                                    # no SIGSTOP pause: the bench's own guard waits
        root = Path(command[command.index("--results-dir") + 1])
        root.mkdir(parents=True, exist_ok=True)
        label = command[command.index("--label") + 1]
        with (root / "results.jsonl").open("a", encoding="utf-8") as out:
            for task in tasks:
                row = {"label": label, "id": task, "passed": True, "seconds": 90}
                if task in carlegid_not_measured:
                    row.update(live_yielded=True, not_measured="disturbed", skipped=NOT_MEASURED, passed=False)
                out.write(json.dumps(row) + "\n")
        return 0

    def run_tasks(tasks, *, meta_dir, guard, reruns, **kwargs):
        assert reruns == DISTURBED_RERUNS and isinstance(guard, NoGuard)          # CARLEGID_LIVE_ENGINE=off here
        meta_dir.mkdir(parents=True, exist_ok=True)
        metas = [{"id": t.id, "task": t.key, "seconds": 120, "stop_reason": "finished",
                  **({"not_measured": "disturbed", "live_yielded": True} if t.id in openhands_not_measured else {})}
                 for t in tasks]
        for meta in metas:
            (meta_dir / f"{meta['id']}.json").write_text(json.dumps(meta))
        seen["openhands"] += len(tasks)
        return metas

    def grade(command, **kwargs):
        calls["graded"].append(command[command.index("--suite") + 2:command.index("--results-dir")])
        graded = [{"label": command[command.index("--label") + 1], "id": task, "passed": order.index(task) == 1,
                   "seconds": 0} for task in calls["graded"][-1]]
        root = Path(command[command.index("--results-dir") + 1])
        root.mkdir(parents=True, exist_ok=True)
        with (root / "results.jsonl").open("a", encoding="utf-8") as out:
            out.write("".join(json.dumps(row) + "\n" for row in graded))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(campaign.staging, "run_bench", run_bench)
    monkeypatch.setattr(campaign.oh, "run_tasks", run_tasks)
    monkeypatch.setattr(campaign.subprocess, "run", grade)
    return plan, order, seen, calls


def _args(root: Path, run: str = "r1", resume: bool = False) -> SimpleNamespace:
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(root=root, run=run, smoke="", budget_s=None, reuse=[], live=[], resume=resume)


def test_the_record_counts_resolved_over_measured_and_grades_only_measured_answers(monkeypatch, tmp_path):
    order = arm_reuse._cut("ca0-rematch")["stopping"]["task_order"]
    plan, order, seen, calls = _world(monkeypatch, tmp_path, carlegid_not_measured=order[1:],
                                      openhands_not_measured=order[:1])
    assert campaign.run_campaign(_args(tmp_path / "run"), plan, arm_reuse.FakeServices(), lambda line: None) == 0
    assert calls["graded"] == [order[1:]]                         # OpenHands' unmeasured answer is not graded
    summary = seen["records"]["r1"]["summary"]
    assert summary["totals"] == {"carlegid": {"resolved": 1, "measured": 1, "not_measured": 1},
                                 "openhands": {"resolved": 1, "measured": 1, "not_measured": 1}}
    assert summary["per_task"] == {order[0]: {"carlegid": True, "openhands": None},
                                   order[1]: {"carlegid": None, "openhands": True}}
    assert summary["comparisons"]["resolved"]["n"] == 0                      # no task measured on both arms
    assert summary["_run"]["complete"] is False and summary["_run"]["not_measured"] == {"carlegid": 1,
                                                                                          "openhands": 1}
    state = state_module.read_state(tmp_path / "run")
    assert state["phase"] == "recorded" and state["commit"] == "abc123def456"


def test_a_stopped_run_resumes_without_running_its_measured_tasks_again(monkeypatch, tmp_path):
    plan, order, seen, calls = _world(monkeypatch, tmp_path)
    root = tmp_path / "run"
    (root / "bench").mkdir(parents=True)
    (root / "state.json").write_text(json.dumps({"plan": plan["id"], "run": "r1", "commit": "abc123def456",
                                                 "phase": "block 1: openhands", "started": "2026-12-23T10:00:00"}))
    (root / "bench" / "results.jsonl").write_text(
        json.dumps({"label": "r1-carlegid", "id": order[0], "passed": True, "seconds": 80}) + "\n"
        + json.dumps({"label": "r1-carlegid", "id": order[1], "passed": False, "live_yielded": True,
                      "not_measured": "disturbed", "skipped": NOT_MEASURED}) + "\n")
    lines: list[str] = []
    assert campaign.run_campaign(_args(root, resume=True), plan, arm_reuse.FakeServices(), lines.append) == 0
    assert calls["carlegid"] == [order[1:]]                       # the measured task is kept, not run again
    assert seen["openhands"] == 2                                 # OpenHands had measured nothing yet
    summary = seen["records"]["r1"]["summary"]
    assert summary["totals"]["carlegid"] == {"resolved": 2, "measured": 2, "not_measured": 0}
    assert state_module.read_state(root)["resumed"] == ["2026-12-23T10:00:00"]


def test_a_finished_run_or_another_commit_is_never_resumed(monkeypatch, tmp_path):
    plan, order, seen, calls = _world(monkeypatch, tmp_path)
    root = tmp_path / "run"
    root.mkdir()
    services, lines = arm_reuse.FakeServices(), []
    for state, why in (({}, "no state.json"),
                       ({"plan": plan["id"], "run": "r1", "commit": "0ld0ld0ld0ld", "phase": "block 1: carlegid"},
                        "measured commit 0ld0ld0ld0ld"),
                       ({"plan": plan["id"], "run": "r1", "commit": "abc123def456", "phase": "recorded"},
                        "finished"),
                       ({"plan": "ca0-other", "run": "r1", "commit": "abc123def456"}, "of plan 'ca0-other'")):
        (root / "state.json").write_text(json.dumps(state))
        assert campaign.run_campaign(_args(root, resume=True), plan, services, lines.append) == 2
        assert why in lines[-1] and services.calls == [] and calls["carlegid"] == []
    assert "clean clone" in state_module.resume_problem({"plan": "p", "run": "r"}, "p", "r", "abc-dirty")


def test_the_openhands_trial_resumes_its_unfinished_run(monkeypatch, tmp_path):
    from engine.maintenance.evaluation import ledger
    pilot = importlib.import_module("trial_openhands")
    work, launched = tmp_path / "work", []
    work.mkdir()
    monkeypatch.setattr(ledger, "commit", lambda: "c0ffeec0ffee")
    monkeypatch.setattr(pilot.common, "finish_on_sigterm", lambda: None)
    monkeypatch.setattr(pilot.subprocess, "run", lambda command, **kw: launched.append(command)
                        or subprocess.CompletedProcess(command, 3))
    (work / "state.json").write_text(json.dumps({"plan": "ca0-trials4", "run": "trials-old", "commit": "c0ffeec0ffee",
                                                 "phase": "block 1: carlegid"}))
    pilot.main(["--facts", str(tmp_path / "f.json"), "--work", str(work)])
    assert launched[-1][launched[-1].index("--run") + 1] == "trials-old" and launched[-1][-1] == "--resume"
    (work / "state.json").write_text(json.dumps({"plan": "ca0-trials4", "run": "trials-old", "commit": "c0ffeec0ffee",
                                                 "phase": "recorded"}))
    pilot.main(["--facts", str(tmp_path / "f.json"), "--work", str(work)])
    assert launched[-1][launched[-1].index("--run") + 1] != "trials-old" and "--resume" not in launched[-1]
