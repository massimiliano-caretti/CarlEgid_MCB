"""
The owner's manual pause of the trials (owner 2026-12-18: "pause them whenever I want without losing the results"),
with fakes only: no GPU, no process, no engine, no model, no waiting. scripts/trials/pause.py and owner_pause.py (the
control file, the run's state, freeing the GPU), supervise.py (the pause inside a trial, --free-gpu's stop, the wait
before a trial), trial_runner.py (the hold between trials, the paused row, the rerun, the budget, --resume), the
screens' checkpoint, the self-pausing trials' detectors and the desktop launchers. A pause or a resume arriving at
any moment is covered: between trials, before the first one (the preparation), during a trial, during a trial's own
pause, while waiting for a busy GPU, twice in a row, after the runner was killed.
"""

from __future__ import annotations

import importlib
import json
import signal
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials", "bench", "training")
import owner_pause as op  # noqa: E402
import pause as pause_cli  # noqa: E402
import run_all  # noqa: E402
import screen_runner as sr  # noqa: E402
import supervise  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_runner  # noqa: E402
import trial_summary as summary  # noqa: E402
import verdicts as vd  # noqa: E402

HOUR = 3600.0


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeChild:
    """Needs `need_s` seconds of running (not frozen) time; records the signals it got."""

    def __init__(self, clock: Clock, need_s: float):
        self.clock, self.need_s = clock, need_s
        self.done_s, self.last, self.frozen, self.signals, self.ended = 0.0, clock.now, False, [], None

    def poll(self):
        if self.ended is None:
            if not self.frozen:
                self.done_s += self.clock.now - self.last
            self.last = self.clock.now
            if self.done_s >= self.need_s:
                self.ended = 0
        return self.ended

    def signal(self, sig):
        self.poll()
        self.signals.append(sig)
        if sig == signal.SIGSTOP:
            self.frozen = True
        elif sig == signal.SIGCONT:
            self.frozen = False
        elif sig in (signal.SIGTERM, signal.SIGKILL) and self.ended is None:
            self.ended = -sig

    def wait(self, timeout):
        return self.ended


class Spawner:
    """spawn(command, env, cwd, log): the command's last word is the child's running time in seconds."""

    def __init__(self, clock: Clock):
        self.clock, self.children, self.commands, self.envs = clock, [], [], []

    def __call__(self, command, env, cwd, log):
        self.commands.append(command)
        self.envs.append(env)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"$ {' '.join(command)}\n", encoding="utf-8")
        child = FakeChild(self.clock, float(command[-1]))
        self.children.append(child)
        return child


class Control:
    """The owner's control file as a function of the fake clock: windows (start, end, mode)."""

    def __init__(self, clock: Clock, *windows: tuple[float, float, str]):
        self.clock, self.windows = clock, windows

    def __call__(self):
        for number, (start, end, mode) in enumerate(self.windows):
            if start <= self.clock.now < end:
                return {"mode": mode, "since": str(start), "id": f"p{number}"}
        return None


def busy_between(clock: Clock, *windows: tuple[float, float]):
    return lambda: next(("a chat on the live CarlEgid" for start, end in windows if start <= clock.now < end), "")


def supervisor(clock: Clock, budget: supervise.Budget, detector=None, control=None, **extra) -> supervise.Supervisor:
    return supervise.Supervisor(budget, detector=detector or (lambda: ""), clock=clock, sleep=clock.sleep,
                                spawn=Spawner(clock), poll_s=5.0, grace_s=1.0, log=lambda text: None,
                                control=control, control_poll_s=5.0, **extra)


def trial(trial_id: str, seconds: float, lane: str = plan.GPU, cap_min: float = 60, **extra) -> plan.Trial:
    return plan.Trial(trial_id, trial_id.upper(), f"trial {trial_id}", lane, cap_min, cap_min / 2, "checks",
                      lambda ctx, s=seconds: ["fake", str(s)], **extra)


class Freer:
    def __init__(self):
        self.calls = 0

    def __call__(self, stop_staging):
        self.calls += 1
        stop_staging()
        return {"staging": "stopped", "processes": {}, "ollama_unloaded": ["qwen3.5:9b"]}


def runner_for(tmp_path, trials, clock, control, detector=None, results=None, staging=None, **extra):
    budget = supervise.Budget(5 * HOUR, clock=clock, spent_s=summary.spent_s(results or {}))
    sup = supervisor(clock, budget, detector)
    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "work", engine="http://127.0.0.1:8783")
    freer = Freer()
    state = op.RunState(ctx.out, clock=clock, every_s=0.0, models=["qwen3.5:9b"])
    runner = trial_runner.Runner(ctx, trials, {}, budget, sup, results=results, parallel=False, log=lambda t: None,
                                 control=control, freer=freer, state=state, staging=staging, **extra)
    return runner, sup, freer


# --------------------------------------------------------------------------- #
# The control file and the state file
# --------------------------------------------------------------------------- #

def test_pause_twice_keeps_the_first_and_free_gpu_upgrades_it_once(tmp_path):
    first, message = op.request_pause(tmp_path, now=lambda: "10:00")
    assert first["mode"] == op.PAUSE and "paused" in message
    again, message = op.request_pause(tmp_path, now=lambda: "10:05")
    assert again["since"] == "10:00" and again["id"] == first["id"] and "nothing changed" in message
    upgraded, message = op.request_pause(tmp_path, free_gpu=True, now=lambda: "10:06")
    assert upgraded["mode"] == op.FREE_GPU and upgraded["id"] != first["id"] and upgraded["since"] == "10:00"
    kept, message = op.request_pause(tmp_path, now=lambda: "10:07")
    assert kept["mode"] == op.FREE_GPU and kept["id"] == upgraded["id"] and "kept as it is" in message
    assert op.read_control(tmp_path)["mode"] == op.FREE_GPU
    assert op.release(tmp_path) is True and op.read_control(tmp_path) is None
    assert op.release(tmp_path) is False                                 # resume twice: harmless


def test_an_unreadable_control_file_is_a_pause_and_writes_leave_no_temporary(tmp_path):
    op.control_path(tmp_path).write_text("{half", encoding="utf-8")
    assert op.read_control(tmp_path)["mode"] == op.PAUSE
    op.release(tmp_path)
    op.request_pause(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == [op.CONTROL]


def test_the_state_file_and_the_latest_run(tmp_path):
    root = tmp_path / "trials"
    old, new, live = root / "2026-12-16", root / "2026-12-17", root / "2026-12-18"
    for folder in (old, new, live):
        folder.mkdir(parents=True)
    (old / "a.json").write_text("{}", encoding="utf-8")
    assert op.latest_run(root, alive=lambda state: False) == old             # only a folder with results
    op.RunState(new, every_s=0).update(state="finished")
    assert op.latest_run(root, alive=lambda state: False) == new             # the last state written
    op.RunState(live, every_s=0).update(state="running")
    op.RunState(new, every_s=0).update(state="finished")                     # written later, but its runner is gone
    assert op.latest_run(root, alive=lambda state: state.get("state") == "running") == live
    assert op.latest_run(tmp_path / "none") is None
    proc = tmp_path / "proc"
    (proc / "41").mkdir(parents=True)
    (proc / "41" / "cmdline").write_bytes(b"python\0scripts/trials/run_all.py\0--resume\0")
    (proc / "42").mkdir()
    (proc / "42" / "cmdline").write_bytes(b"firefox\0")
    assert op.runner_alive({"pid": 41}, proc) and not op.runner_alive({"pid": 42}, proc)
    assert not op.runner_alive({"pid": 43}, proc) and not op.runner_alive({}, proc)


def test_the_state_is_written_at_events_and_throttled_between(tmp_path):
    clock = Clock()
    state = op.RunState(tmp_path, clock=clock, every_s=30.0)
    state.update(state="running", current={"gpu": {"trial": "a"}})
    state.update(force=False, current={"cpu": {"trial": "c"}})               # within 30 s: kept, not written
    assert op.read_state(tmp_path)["current"] == {"gpu": {"trial": "a"}}
    clock.now = 31
    state.update(force=False)
    assert op.read_state(tmp_path)["current"] == {"gpu": {"trial": "a"}, "cpu": {"trial": "c"}}
    state.update(current={"gpu": None})
    assert op.read_state(tmp_path)["current"] == {"cpu": {"trial": "c"}}


# --------------------------------------------------------------------------- #
# Freeing the GPU
# --------------------------------------------------------------------------- #

def test_only_the_gpu_trials_processes_of_this_run_are_found(tmp_path):
    proc, out = tmp_path / "proc", tmp_path / "out"

    def process(pid: int, *env: str) -> None:
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "environ").write_bytes(b"\0".join(item.encode() for item in env) + b"\0")

    gpu = op.trial_env(out, "gpu")
    process(10, *(f"{k}={v}" for k, v in gpu.items()), "HOME=/h")                     # a trial's llama-server
    process(11, *(f"{k}={v}" for k, v in op.trial_env(out, "cpu").items()))           # a CPU trial: left alone
    process(12, f"{op.RUN_ENV}={tmp_path / 'other'}", f"{op.LANE_ENV}=gpu")             # another run
    process(13, "HOME=/h")                                                             # the owner's programs
    assert op.trial_processes(out, "gpu", proc) == [10]
    assert op.PAUSE_ENV in gpu and op.PAUSE_ENV not in op.trial_env(out, "cpu")


def test_stopping_processes_terms_then_kills_the_ones_left():
    sent, alive = [], {1: True, 2: True}

    def kill(pid, sig):
        sent.append((pid, sig))
        if sig in (signal.SIGTERM, signal.SIGKILL) and pid == 1:
            alive[1] = False
        if sig == signal.SIGKILL:
            alive[pid] = False

    found = op.stop_processes([1, 2], kill=kill, alive=lambda pid: alive[pid], sleep=lambda s: None, grace_s=2)
    assert found == {1: "stopped", 2: "killed"}
    assert (2, signal.SIGCONT) in sent and (2, signal.SIGTERM) in sent and (2, signal.SIGKILL) in sent
    assert (1, signal.SIGKILL) not in sent


def test_only_the_runs_models_are_unloaded_from_ollama():
    calls = []

    def call(path, body=None):
        calls.append((path, body))
        return {"models": [{"name": "qwen3.5:9b"}, {"name": "owners-model:7b"}]} if path == "/api/ps" else {}

    assert op.unload_models(["qwen3.5:9b", "qwen3.5:4b"], call=call) == ["qwen3.5:9b"]
    assert calls[1:] == [("/api/generate", {"model": "qwen3.5:9b", "keep_alive": 0})]
    assert op.unload_models(["x"], call=lambda path, body=None: (_ for _ in ()).throw(OSError("down"))) == []


def test_free_gpu_stops_the_staging_the_processes_and_the_models(tmp_path):
    order = []
    report = op.free_gpu(tmp_path, ["m"], stop_staging=lambda: order.append("staging"),
                         find=lambda out: order.append("find") or [7], stop=lambda pids: order.append("stop") or
                         {7: "stopped"}, unload=lambda names: order.append("unload") or ["m"], log=lambda t: None)
    assert order == ["staging", "find", "stop", "unload"]
    assert report == {"staging": "stopped", "processes": {"7": "stopped"}, "ollama_unloaded": ["m"]}
    broken = op.free_gpu(tmp_path, [], stop_staging=lambda: 1 / 0, find=lambda out: [], unload=lambda n: [],
                         log=lambda t: None)
    assert broken["staging"].startswith("not stopped") and broken["processes"] == {}


# --------------------------------------------------------------------------- #
# The supervisor: the pause inside a trial
# --------------------------------------------------------------------------- #

def test_a_manual_pause_freezes_the_trial_with_no_time_limit(tmp_path):
    clock = Clock()
    budget = supervise.Budget(5 * HOUR, clock=clock)
    sup = supervisor(clock, budget, control=Control(clock, (100, 100 + 2 * 24 * HOUR, op.PAUSE)), max_pause_s=900)
    out = sup.run(["fake", "500"], {}, tmp_path, tmp_path / "x.log", cap_s=600)        # two days, cap 10 min
    child = sup.spawn.children[0]
    assert out.exit_code == 0 and not out.stopped                     # never stopped by MAX_PAUSE_S nor its cap
    assert child.signals[:2] == [signal.SIGSTOP, signal.SIGCONT] and len(out.pauses) == 1
    assert out.paused_s == pytest.approx(2 * 24 * HOUR, abs=10) and out.owner_paused_s == pytest.approx(out.paused_s)
    assert 495 <= out.active_s <= 510 and budget.used() == pytest.approx(out.active_s, abs=10)
    assert budget.owner_paused_s == pytest.approx(out.paused_s) and "paused by the owner" in out.pauses[0]["reason"]


def test_free_gpu_stops_the_trial_at_once(tmp_path):
    clock = Clock()
    sup = supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), control=Control(clock, (120, 9e9, op.FREE_GPU)))
    out = sup.run(["fake", "500"], {}, tmp_path, tmp_path / "x.log", cap_s=600)
    child = sup.spawn.children[0]
    assert out.stopped == "owner" and out.exit_code == -signal.SIGTERM and 120 <= out.active_s <= 125
    assert child.signals[-2:] == [signal.SIGCONT, signal.SIGTERM]


def test_pause_then_free_gpu_during_a_trial_and_free_gpu_during_its_own_pause(tmp_path):
    clock = Clock()
    control = Control(clock, (50, 300, op.PAUSE), (300, 9e9, op.FREE_GPU))           # pause, then the upgrade
    sup = supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), control=control)
    out = sup.run(["fake", "500"], {}, tmp_path, tmp_path / "a.log", cap_s=600)
    assert out.stopped == "owner" and signal.SIGSTOP in sup.spawn.children[0].signals
    assert 50 <= out.active_s <= 55 and out.paused_s == pytest.approx(250, abs=5)
    clock2 = Clock()                                                    # a self trial paused for a chat, then the owner
    sup2 = supervisor(clock2, supervise.Budget(5 * HOUR, clock=clock2), busy_between(clock2, (10, 9e9)),
                      control=Control(clock2, (200, 9e9, op.FREE_GPU)))
    out2 = sup2.run(["fake", "500"], {}, tmp_path, tmp_path / "b.log", 600, pause="self")
    assert out2.stopped == "owner" and sup2.spawn.children[0].signals[-1] == signal.SIGTERM


def test_the_busy_limit_counts_only_the_busy_stretches(tmp_path):
    clock = Clock()
    sup = supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), busy_between(clock, (0, 9e9)),
                     control=Control(clock, (500, 5000, op.PAUSE)), max_pause_s=900)
    out = sup.run(["fake", "300"], {}, tmp_path, tmp_path / "p.log", 900)
    # busy 0-500 (500 s), the owner's 500-5000 (no limit), busy again from 5000: stopped at 5900
    assert out.stopped == "pause" and clock.now == pytest.approx(5900, abs=10)
    assert out.owner_paused_s == pytest.approx(4500, abs=10)


def test_a_cpu_trial_runs_on_through_a_manual_pause(tmp_path):
    clock = Clock()
    sup = supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), control=Control(clock, (0, 9e9, op.FREE_GPU)))
    out = sup.run(["fake", "100"], {}, tmp_path, tmp_path / "c.log", 900, gpu=False)
    assert out.exit_code == 0 and not out.stopped and sup.spawn.children[0].signals == []


def test_the_wait_for_a_free_gpu_gives_way_to_the_owner(tmp_path):
    clock = Clock()
    budget, freed = supervise.Budget(5 * HOUR, clock=clock), []
    sup = supervisor(clock, budget, busy_between(clock, (0, 9e9)), control=Control(clock, (300, 9e9, op.PAUSE)),
                     max_pause_s=600, free=lambda log: freed.append(1))
    assert sup.wait_free() == supervise.OWNER and budget.paused_s == pytest.approx(300, abs=5)
    assert sup.wait_free() == supervise.OWNER and freed == [1]           # paused already: nothing unloaded meanwhile


# --------------------------------------------------------------------------- #
# The runner: holds, the paused row, the rerun, the budget
# --------------------------------------------------------------------------- #

def test_a_pause_between_trials_holds_the_next_one_and_is_not_trial_time(tmp_path):
    clock = Clock()
    trials = [trial("a", 100), trial("b", 100)]
    runner, sup, freer = runner_for(tmp_path, trials, clock, Control(clock, (100, 3 * HOUR, op.PAUSE)))
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed", "passed"] and freer.calls == 0
    assert json.loads((tmp_path / "out" / "b.json").read_text(encoding="utf-8"))["started"]
    assert sup.spawn.children[1].last >= 3 * HOUR                       # b started after the resume
    assert runner.budget.used() == pytest.approx(200, abs=15) and runner.budget.owner_paused_s >= 3 * HOUR - 110
    assert "by you" in (tmp_path / "out" / "SUMMARY.md").read_text(encoding="utf-8")
    assert op.read_state(tmp_path / "out")["state"] == "finished"


def test_a_pause_before_the_first_trial_holds_the_whole_run(tmp_path):
    """The owner paused during the preparation (or before a --resume): nothing starts until the resume."""
    clock = Clock()
    seen = []
    control = Control(clock, (0, 600, op.PAUSE))
    runner, sup, _ = runner_for(tmp_path, [trial("a", 60)], clock, lambda: seen.append(clock.now) or control())
    runner.run()
    assert sup.spawn.children[0].last >= 600 and runner.budget.used() == pytest.approx(60, abs=10)


def test_free_gpu_during_a_trial_records_it_paused_frees_once_and_runs_it_again(tmp_path):
    class FakeStaging:
        started, starts, stops = False, 0, 0

        def start(self):
            self.starts, self.started = self.starts + 1, True
            return ""

        def stop(self):
            self.stops, self.started = self.stops + 1, False

    clock, staging = Clock(), FakeStaging()
    trials = [trial("a", 600, staging=True, needs=("staging",), switches=("some.switch",))]
    written = []
    real = vd.replace_trial
    runner, sup, freer = runner_for(tmp_path, trials, clock, Control(clock, (100, 400, op.FREE_GPU)), staging=staging)
    runner._verdicts = lambda t, row: written.append(row["status"]) or real(runner.ctx.out, t.id, [])
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed"] and freer.calls == 1       # freed once for that pause
    assert len(sup.spawn.children) == 2 and sup.spawn.children[0].signals[-1] == signal.SIGTERM
    assert written == ["passed"]                                        # never not_measured for the paused attempt
    assert staging.starts == 2 and staging.stops >= 2                   # stopped by the free, started again
    # 100 s thrown away and given back: the 5 hours count the full rerun only
    assert runner.budget.used() == pytest.approx(600, abs=15) and runner.budget.refunded_s == pytest.approx(100, abs=6)
    assert summary.spent_s(summary.load_results(tmp_path / "out")) == pytest.approx(600, abs=6)
    state = op.read_state(tmp_path / "out")
    assert state["freed"] == "p0" and state["freed_report"]["ollama_unloaded"] == ["qwen3.5:9b"]


def test_a_paused_row_is_on_disk_while_the_run_waits(tmp_path):
    clock = Clock()
    trials = [trial("a", 600)]
    seen = {}

    def control():
        if clock.now >= 200 and "row" not in seen:                    # while held: what pause.py status sees
            seen["row"] = json.loads((tmp_path / "out" / "a.json").read_text(encoding="utf-8"))
            seen["state"] = op.read_state(tmp_path / "out")
            seen["text"] = pause_cli.status_text(tmp_path / "out", seen["state"], alive=True)
        return Control(clock, (100, 400, op.FREE_GPU))()

    runner, _, _ = runner_for(tmp_path, trials, clock, control)
    runner.run()
    assert seen["row"]["status"] == "paused" and "runs again from its start" in seen["row"]["reason"]
    assert seen["state"]["state"] == "paused" and seen["state"]["left"] == ["a"]
    assert "paused by you, to run again: a" in seen["text"] and "Runner: alive" in seen["text"]


def test_a_resumable_trial_keeps_its_checkpoint_and_its_time(tmp_path):
    clock = Clock()
    trials = [trial("s", 600, resumable=True)]
    checkpoint = trial_runner.checkpoint_path(tmp_path / "out", "s")
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_text('{"runs": []}', encoding="utf-8")
    runner, _, _ = runner_for(tmp_path, trials, clock, Control(clock, (100, 400, op.FREE_GPU)))
    rows = runner.run()
    assert rows[0]["status"] == "passed" and checkpoint.is_file()
    assert rows[0]["spent_before_s"] == pytest.approx(100, abs=6) and runner.budget.refunded_s == 0
    assert runner.budget.used() == pytest.approx(700, abs=15)
    assert summary.spent_s(summary.load_results(tmp_path / "out")) == pytest.approx(700, abs=10)


def test_free_gpu_while_waiting_for_a_busy_gpu(tmp_path):
    clock = Clock()
    runner, sup, freer = runner_for(tmp_path, [trial("a", 60)], clock, Control(clock, (200, 500, op.FREE_GPU)),
                                    detector=busy_between(clock, (0, 300)))
    rows = runner.run()
    assert rows[0]["status"] == "passed" and freer.calls == 1 and len(sup.spawn.children) == 1
    assert sup.spawn.children[0].last >= 500


def test_resume_after_the_runner_was_killed(tmp_path):
    """Results of a killed run: a trial done, one paused by the owner, one that was running (no row, a checkpoint).
    The same command with --resume keeps the first, runs the others; the checkpoints are kept."""
    out = tmp_path / "out"
    base = {"lane": plan.GPU, "item": "X", "title": "x"}
    summary.write_result(out, {**base, "trial": "a", "status": "passed", "active_s": 100})
    summary.write_result(out, {**base, "trial": "b", "status": "paused", "active_s": 50, "counted": False})
    summary.write_result(out, {**base, "trial": "c", "status": "stopped", "stopped": "cap", "active_s": 60})
    for name in ("b", "d", "c"):
        trial_runner.checkpoint_path(out, name).write_text("{}", encoding="utf-8")
    results = summary.load_results(out)
    assert set(results) == {"a", "b", "c"} and summary.spent_s(results) == pytest.approx(160)
    clock = Clock()
    runner, sup, _ = runner_for(tmp_path, [trial(n, 30) for n in "abcd"], clock, lambda: None, results=results)
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed"] * 4 and len(sup.spawn.children) == 3
    assert trial_runner.checkpoint_path(out, "b").is_file() and trial_runner.checkpoint_path(out, "d").is_file()
    assert not trial_runner.checkpoint_path(out, "c").exists()          # stopped at its cap: a fresh run


def test_the_cpu_lane_ends_its_trial_and_holds_the_next(tmp_path):
    clock = Clock()
    trials = [trial("g", 30, opens_cpu_lane=True), trial("c1", 200, lane=plan.CPU),
              trial("c2", 30, lane=plan.CPU)]
    control = Control(clock, (50, 1000, op.FREE_GPU))
    runner, sup, freer = runner_for(tmp_path, trials, clock, control)
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed"] * 3
    c1, c2 = sup.spawn.children[0], sup.spawn.children[1]                 # parallel=False: the CPU lane first
    assert c1.signals == [] and c2.last >= 1000                          # c1 ran on, c2 waited for the resume
    gpu_env, cpu_env = sup.spawn.envs[2], sup.spawn.envs[0]
    assert gpu_env[op.LANE_ENV] == "gpu" and gpu_env[op.PAUSE_ENV].endswith(op.CONTROL)
    assert cpu_env[op.LANE_ENV] == "cpu" and op.PAUSE_ENV not in cpu_env


def test_ctrl_c_during_a_pause_keeps_the_paused_row(tmp_path):
    clock = Clock()
    runner, sup, _ = runner_for(tmp_path, [trial("a", 600), trial("b", 60)], clock,
                                Control(clock, (100, 9e9, op.FREE_GPU)))

    def interrupt(seconds):
        if clock.now > 1000:
            raise KeyboardInterrupt
        clock.now += seconds

    sup.sleep = interrupt
    rows = runner.run()
    assert [row["status"] for row in rows] == ["paused", "skipped"] and runner.budget.hold_since is None
    text = (tmp_path / "out" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "1 trial(s) paused by you" in text and not summary.done(summary.load_results(tmp_path / "out"), "a")


# --------------------------------------------------------------------------- #
# The trials that pause themselves, the screens' checkpoint
# --------------------------------------------------------------------------- #

def test_the_self_pausing_trials_see_the_owners_pause(tmp_path, monkeypatch):
    import live_chat_guard
    import lora_backend_bench

    control = tmp_path / op.CONTROL
    monkeypatch.setenv(op.PAUSE_ENV, str(control))
    asked = []
    assert live_chat_guard.live_chats(["http://x"], get=lambda url: asked.append(url) or {}) == []
    control.write_text("{}", encoding="utf-8")
    assert live_chat_guard.live_chats(["http://x"], get=lambda url: asked.append(url) or {}) == [
        live_chat_guard.OWNER_PAUSE] and asked == ["http://x/api/chat-active/all"]
    assert lora_backend_bench.chats_active() and "paused by the owner" in lora_backend_bench.busy_reason(10_000)
    monkeypatch.delenv(op.PAUSE_ENV)
    assert not live_chat_guard.owner_paused() and not lora_backend_bench.owner_paused()


def test_the_screens_go_on_from_their_checkpoint(tmp_path):
    class Copy:
        def __init__(self, name):
            self.name = name

        def start(self):
            started.append(self.name)
            return ""

        def stop(self):
            pass

    module = importlib.import_module("screens_engine")
    path = tmp_path / "screens-engine.checkpoint.json"
    started, calls = [], []
    runner = lambda copy: lambda probe, fields, checks: calls.append(probe.message) or {"text": "ok", "seconds": 1.0}
    first = sr.run_group(module, lambda name, settings: Copy(name), runner, log=lambda line: None,
                         save=lambda runs: sr.save_checkpoint(path, runs))
    copies, runs = first.copies_started, len(first.runs)
    restored = sr.load_checkpoint(path)
    assert copies > 1 and len(restored) == runs and restored == first.runs
    started.clear()
    again = sr.run_group(module, lambda name, settings: Copy(name), runner, log=lambda line: None, restored=restored)
    assert again.copies_started == 0 and again.copies_restored == copies and again.runs == first.runs
    partial = dict(list(restored.items())[:-1])                          # the last copy was stopped half way
    calls.clear()
    third = sr.run_group(module, lambda name, settings: Copy(name), runner, log=lambda line: None, restored=partial)
    assert third.copies_started == 1 and third.copies_restored == copies - 1 and len(third.runs) == runs
    assert sr.load_checkpoint(tmp_path / "absent.json") == {}
    (tmp_path / "bad.json").write_text("[", encoding="utf-8")
    assert sr.load_checkpoint(tmp_path / "bad.json") == {}


def test_the_screens_trials_keep_a_checkpoint_and_the_others_do_not(tmp_path):
    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "w")
    resumable = {t.id for t in plan.PLAN if t.resumable}
    assert resumable == {"screens-engine", "screens-chat", "screens-media", "screens-code"}
    for item in plan.PLAN:
        command = item.command(ctx)
        if item.id in resumable:
            assert command[command.index("--checkpoint") + 1] == str(trial_runner.checkpoint_path(ctx.out, item.id))
        else:
            assert "--checkpoint" not in command


# --------------------------------------------------------------------------- #
# The owner's command and the launchers
# --------------------------------------------------------------------------- #

def test_the_pause_command_at_any_moment(tmp_path):
    out, lines = tmp_path / "2026-12-18", []
    out.mkdir()
    assert pause_cli.do_resume(out, lines.append) == 0 and "was not paused" in lines[-1]
    assert pause_cli.do_pause(out, False, 0, lines.append) == 0 and op.read_control(out)["mode"] == op.PAUSE
    assert "not running" in " ".join(lines)
    freed = []
    assert pause_cli.do_pause(out, True, 0, lines.append, free_now=lambda: freed.append(1) or {"processes": {}}) == 0
    assert freed == [1] and op.read_control(out)["mode"] == op.FREE_GPU           # the runner dead: freed here
    assert "PAUSED by you" in pause_cli.status_text(out, {}, alive=False)
    assert pause_cli.do_resume(out, lines.append) == 0 and op.read_control(out) is None
    assert pause_cli.do_resume(out, lines.append) == 0 and "was not paused" in lines[-1]


def test_free_gpu_waits_for_the_runners_answer(tmp_path, monkeypatch):
    out, lines = tmp_path / "run", []
    out.mkdir()
    op.RunState(out, every_s=0).update(state="running")
    monkeypatch.setattr(op, "runner_alive", lambda state: True)
    asked = []

    def waiter(folder, pause_id, wait_s):
        asked.append(pause_id)
        op.RunState(out, every_s=0, **op.read_state(out)).update(freed=pause_id, freed_report={
            "processes": {"9": "stopped"}, "ollama_unloaded": ["qwen3.5:4b"]})
        return True

    monkeypatch.setattr(pause_cli, "gpu_memory", lambda: "")
    pause_cli.do_pause(out, True, 30, lines.append, waiter=waiter)
    assert asked == [op.read_control(out)["id"]] and "GPU freed" in lines[-1] and "qwen3.5:4b" in lines[-1]


def test_the_status_counts_the_results(tmp_path):
    out = tmp_path / "run"
    base = {"lane": plan.GPU, "item": "X", "title": "x"}
    summary.write_result(out, {**base, "trial": "a", "status": "passed"})
    summary.write_result(out, {**base, "trial": "b", "status": "skipped"})
    op.request_pause(out, free_gpu=True)
    op.RunState(out, every_s=0).update(left=["c", "d"], budget={"used_s": 600, "cap_s": 18000, "paused_s": 120,
                                                                "owner_paused_s": 60})
    text = pause_cli.status_text(out, alive=False)
    assert "2 done (1 passed, 1 skipped), 2 left" in text and "10.0 min of 300.0 min" in text
    assert "free_gpu" in text and "--resume" in text
    assert pause_cli.find_run(str(out)) == out.resolve()


def test_the_desktop_launchers_are_templates():
    folder = SCRIPTS / "trials" / "desktop"
    names = {}
    for path in sorted(folder.glob("*.desktop")):
        text = path.read_text(encoding="utf-8")
        names[next(line[5:] for line in text.splitlines() if line.startswith("Name="))] = text
        assert "@REPO@/scripts/trials/pause.py" in text and "@PYTHON@" in text and "/home/" not in text
    assert set(names) == {"Prove CarlEgid: pausa (libera la GPU)", "Prove CarlEgid: riprendi", "Prove CarlEgid: stato"}
    assert "pause --free-gpu --notify" in names["Prove CarlEgid: pausa (libera la GPU)"]
    assert "resume --notify" in names["Prove CarlEgid: riprendi"] and "status --notify" in names["Prove CarlEgid: stato"]


def test_the_dry_run_names_the_pause_and_the_optional_trials(monkeypatch, capsys):
    monkeypatch.setattr(plan, "preconditions", lambda ctx, root: {})
    monkeypatch.setattr(run_all, "extra_preconditions", lambda module, ctx: {})
    assert run_all.main(["--dry-run", "--date", "test-dry"]) == 0
    text = capsys.readouterr().out
    assert "scripts/trials/pause.py pause" in text and "--free-gpu" in text
    assert "gpu-artifact-answer-first" in text and "(already measured, adopted)" in text
    assert not (run_all.ROOT / "data" / "trials" / "test-dry").exists()
    assert run_all.run_models(plan.Ctx(out=Path("o"), work=Path("w"))) == ("bge-m3", "qwen3-vl:8b", "qwen3.5:4b",
                                                                           "qwen3.5:9b")
