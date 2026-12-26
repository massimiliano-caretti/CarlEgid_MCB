"""
scripts/trials/run_all.py, the one command for the trials left (owner, 2026-12-10), with fakes only: no GPU, no
process, no engine, no model, no waiting. The plan's order and caps, the 5-hour stop, the pause and resume on a busy
GPU (a fake detector and a fake clock), --resume, a skip with its reason (docker-compose missing), the summary, the
dry run, the collectors and the pure parts of the thin wrappers.
"""

from __future__ import annotations

import re
import json
import signal
import subprocess
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials", "bench")
import run_all  # noqa: E402
import supervise  # noqa: E402
import trial_common  # noqa: E402
import trial_plan as plan  # noqa: E402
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

    def __init__(self, clock: Clock, need_s: float, code: int = 0):
        self.clock, self.need_s, self.code = clock, need_s, code
        self.done_s, self.last, self.frozen, self.signals, self.ended = 0.0, clock.now, False, [], None

    def poll(self):
        if self.ended is None:
            if not self.frozen:
                self.done_s += self.clock.now - self.last
            self.last = self.clock.now
            if self.done_s >= self.need_s:
                self.ended = self.code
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
        self.clock, self.children, self.commands = clock, [], []

    def __call__(self, command, env, cwd, log):
        self.commands.append(command)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"$ {' '.join(command)}\n", encoding="utf-8")
        child = FakeChild(self.clock, float(command[-1]))
        self.children.append(child)
        return child


def busy_between(clock: Clock, *windows: tuple[float, float]):
    return lambda: next(("a chat on the live CarlEgid" for start, end in windows if start <= clock.now < end), "")


def make_supervisor(clock: Clock, budget: supervise.Budget, detector=None, **extra) -> supervise.Supervisor:
    return supervise.Supervisor(budget, detector=detector or (lambda: ""), clock=clock, sleep=clock.sleep,
                                spawn=Spawner(clock), poll_s=5.0, grace_s=1.0, log=lambda text: None, **extra)


def trial(trial_id: str, seconds: float, lane: str = plan.GPU, cap_min: float = 60, **extra) -> plan.Trial:
    return plan.Trial(trial_id, trial_id.upper(), f"trial {trial_id}", lane, cap_min, cap_min / 2, "checks",
                      lambda ctx, s=seconds: ["fake", str(s)], **extra)


def runner_for(tmp_path, trials, clock=None, detector=None, checks=None, results=None, cap_h=5.0, **extra):
    clock = clock or Clock()
    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "work", engine="http://127.0.0.1:8783")
    budget = supervise.Budget(cap_h * HOUR, clock=clock, spent_s=summary.spent_s(results or {}))
    sup = make_supervisor(clock, budget, detector)
    return run_all.Runner(ctx, trials, checks or {}, budget, sup, results=results, parallel=False,
                          log=lambda text: None, **extra), sup, clock


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_the_plan_keeps_its_order_and_lanes():
    assert [t.id for t in plan.gpu_trials()] == [
        "latency", "screens-engine", "pc51-techniques", "inf7-decode", "gpu-benches", "pc24-editor-clients",
        "pc24-editor-live", "pc54-guided-gate", "pc75-team", "pc7-project", "pc32-batch", "sdk-scenario9",
        "pc23-action", "judge-validation", "screens-chat", "screens-media", "training-switches", "screens-code",
        "pc8-proof-live", "pc8-openhands",
        # if time remains (after both lanes): the switch trials first, then the two described-only measurements
        "llamacpp-calibration", "agent-reliability", "engine-selector", "lean-mode", "pc8-review-seeded",
        "minimal-loop"]
    assert all(t.if_time for t in plan.gpu_trials()[-6:]) and not any(t.if_time for t in plan.gpu_trials()[:-6])
    assert [t.id for t in plan.cpu_trials()] == ["pc31-container", "docker-smoke", "pc8-localization"]
    # the shared staging copy's trials are contiguous: it is started once and stopped once, before the own copies
    shared = [index for index, t in enumerate(plan.gpu_trials()) if t.staging]
    assert shared == list(range(shared[0], shared[-1] + 1))
    assert not any(t.own_staging for t in plan.gpu_trials()[shared[0]:shared[-1] + 1])
    # every trial before the CPU lane opens measures in quiet; the lane opens once
    opens = next(index for index, t in enumerate(plan.gpu_trials()) if t.opens_cpu_lane)
    assert all(t.quiet for t in plan.gpu_trials()[:opens]) and sum(1 for t in plan.PLAN if t.opens_cpu_lane) == 1
    # the judge's validation runs before the screens that ask the judge
    ids = [t.id for t in plan.PLAN]
    assert ids.index("judge-validation") < min(ids.index("screens-chat"), ids.index("screens-media"))


def test_every_trial_fits_in_the_owners_five_hours_with_margin():
    """Owner 2026-12-11: every trial left in one run; the GPU lane under 4 h 45 min with every trial to its cap
    (staging setup included), about 4 h expected at most, the 5-hour hard stop kept."""
    # optional trials, run only when named (artifacts gap 8, 2026-12-13: the five hours are full; the owner decides)
    assert plan.TOTAL_CAP_MIN == 5 * 60
    assert [t.id for t in plan.OPTIONAL] == ["gpu-artifact-proactive", "gpu-artifact-proactive-more",
                                             "gpu-artifact-answer-first"]
    times = plan.estimate(plan.PLAN)
    assert times["max_min"] < plan.GPU_CAP_MIN <= 285 and times["expected_min"] <= plan.GPU_EXPECTED_MIN <= 245
    assert times["cpu_max_min"] <= times["max_min"]                                   # the CPU lane runs beside
    assert times["cpu_expected_min"] <= times["cpu_window_min"]       # it ends before the next trial measuring times
    assert all(t.estimate_min <= t.cap_min for t in plan.PLAN)
    reduced = {t.id for t in plan.PLAN if t.reduced}
    assert {"pc51-techniques", "pc54-guided-gate", "pc75-team", "pc7-project", "pc8-openhands", "minimal-loop",
            "screens-chat", "screens-code", "gpu-benches", "training-switches", "latency"} <= reduced
    assert all(t.cannot_show for t in plan.PLAN if t.switches and t.reduced)          # every reduced judge says so
    assert next(t for t in plan.PLAN if t.id == "pc54-guided-gate").opens_cpu_lane
    assert all(t.quiet for t in plan.PLAN if t.id in ("pc51-techniques", "inf7-decode", "gpu-benches", "latency",
                                                       "pc24-editor-live", "training-switches", "screens-code"))
    assert plan.PENDING_LATER == ()                       # owner 2026-12-11: nothing left for later
    assert any("PC-2.1.D" in name for name, _ in plan.SKIPPED_BY_OWNER)                # the cloud step: not trialled
    assert not any("PC-3.1" in name or "PC-3.3" in name for name, _ in plan.SKIPPED_BY_OWNER)  # agent A's trials


def test_the_screen_slots_end_before_their_caps():
    for group, slot in plan.SCREEN_SLOT_MIN.items():
        trial = next(t for t in plan.PLAN if t.id == f"screens-{group}")
        assert slot <= trial.cap_min - 1, group                    # the verdicts are written before the cap


def test_every_switch_of_the_gpu_lane_has_exactly_one_judging_trial():
    import plan_cpu_extra

    owners: dict[str, list[str]] = {}
    whole = run_all.with_extra(plan.PLAN, (), plan_cpu_extra.gpu_trials())       # agent A's image / video LoRA
    for item in whole:
        for switch in item.switches:
            owners.setdefault(switch, []).append(item.id)
        assert len(set(item.switches)) == len(item.switches), item.id
    assert not {switch: ids for switch, ids in owners.items() if len(ids) > 1}
    assert len(owners) == 186 and plan.coverage(whole) == {switch: ids[0] for switch, ids in owners.items()}
    assert owners["mlresearch.training_video"] == ["gpu-media-lora"] and owners["agent.yarn"] == ["screens-engine"]
    assert {owners[s][0] for s in ("llamacpp.self_calibration", "agent.run_model_by_reliability",
                                   "engines.selector")} == {"llamacpp-calibration", "agent-reliability",
                                                            "engine-selector"}


def test_part_c_and_the_project_keep_their_reductions():
    part_c = next(t for t in plan.PLAN if t.id == "pc8-proof-live")
    assert part_c.cap_min <= 15 and part_c.estimate_min <= 12 and part_c.lane == plan.GPU and part_c.pause == "self"
    assert part_c.own_staging and not part_c.staging and "model" in part_c.needs
    project = next(t for t in plan.PLAN if t.id == "pc7-project")
    assert project.cap_min <= 25 and project.estimate_min <= 20 and project.reduced and project.pause == "self"


def test_the_commands_name_existing_scripts_and_only_the_staging_engine(tmp_path):
    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "work", training_python="/py", base_model="/m",
                   engine="http://127.0.0.1:8783")
    for item in plan.PLAN:
        command = item.command(ctx)
        scripts = [Path(part) for part in command if part.endswith((".py", ".sh")) and "/" in part]
        assert scripts and all(path.is_file() for path in scripts), item.id
        assert not any(f":{port}" in part for part in command for port in range(8770, 8782)), item.id
    pc51 = next(t for t in plan.PLAN if t.id == "pc51-techniques").command(ctx)
    assert pc51[pc51.index("--rounds") + 1] == "1"
    team = next(t for t in plan.PLAN if t.id == "pc75-team").command(ctx)
    assert "--extended" not in team and team[team.index("--arms") + 1:team.index("--arms") + 3] == ["single", "team"]
    openhands = next(t for t in plan.PLAN if t.id == "pc8-openhands").command(ctx)
    assert openhands[openhands.index("--plan") + 1] == "ca0-trials4"


def test_a_trial_without_its_precondition_is_skipped_with_the_fix(tmp_path):
    ctx = plan.Ctx(out=tmp_path, work=tmp_path)
    docker = next(t for t in plan.PLAN if t.id == "docker-smoke")
    reason = plan.skip_reason(docker, {"docker_compose": {"ok": False, "detail": ""}}, ctx)
    assert "sudo apt install docker-compose-v2" in reason
    assert plan.skip_reason(docker, {"docker_compose": {"ok": True, "detail": ""}}, ctx) == ""
    guided = next(t for t in plan.PLAN if t.id == "pc54-guided-gate")
    ok = {name: {"ok": True} for name in ("base_model", "model")}
    ctx.staging_error = "port 8783 taken"
    assert "staging engine did not start" in plan.skip_reason(guided, ok, ctx)


# --------------------------------------------------------------------------- #
# The supervisor: caps, the 5 hours, pauses
# --------------------------------------------------------------------------- #

def test_a_trial_is_stopped_cleanly_at_its_cap(tmp_path):
    clock = Clock()
    sup = make_supervisor(clock, supervise.Budget(5 * HOUR, clock=clock))
    out = sup.run(["fake", "9999"], {}, tmp_path, tmp_path / "x.log", cap_s=600)
    child = sup.spawn.children[0]
    assert out.stopped == "cap" and 600 <= out.active_s < 610
    assert child.signals[-2:] == [signal.SIGCONT, signal.SIGTERM] and out.exit_code == -signal.SIGTERM


def test_a_busy_gpu_freezes_the_trial_and_its_pause_is_not_trial_time(tmp_path):
    clock = Clock()
    budget = supervise.Budget(5 * HOUR, clock=clock)
    sup = make_supervisor(clock, budget, busy_between(clock, (100, 1300)))
    out = sup.run(["fake", "500"], {}, tmp_path, tmp_path / "x.log", cap_s=600)     # 20 min paused, cap 10 min
    child = sup.spawn.children[0]
    assert out.exit_code == 0 and not out.stopped
    assert signal.SIGSTOP in child.signals and signal.SIGCONT in child.signals
    assert child.signals.index(signal.SIGSTOP) < child.signals.index(signal.SIGCONT)
    assert 1195 <= out.paused_s <= 1205 and 495 <= out.active_s <= 510 and len(out.pauses) == 1
    assert budget.paused_s == pytest.approx(out.paused_s) and budget.used() == pytest.approx(out.active_s, abs=6)


def test_a_yield_pause_stops_the_staging_turns_and_self_only_stops_the_clock(tmp_path):
    clock = Clock()
    asked = []
    sup = make_supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), busy_between(clock, (50, 200)),
                          yielder=lambda engine: asked.append(engine) or 2)
    out = sup.run(["fake", "300"], {}, tmp_path, tmp_path / "y.log", 900, pause="yield", engine="http://s:8783")
    assert asked == ["http://s:8783"] and out.yielded == 2 and signal.SIGSTOP in sup.spawn.children[0].signals
    clock2 = Clock()
    sup2 = make_supervisor(clock2, supervise.Budget(5 * HOUR, clock=clock2), busy_between(clock2, (50, 200)))
    out2 = sup2.run(["fake", "300"], {}, tmp_path, tmp_path / "z.log", 900, pause="self")
    assert sup2.spawn.children[0].signals == [] and out2.paused_s > 0 and out2.active_s < 300


def test_a_cpu_trial_never_pauses(tmp_path):
    clock = Clock()
    sup = make_supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), lambda: "always busy")
    out = sup.run(["fake", "100"], {}, tmp_path, tmp_path / "c.log", 900, gpu=False)
    assert out.exit_code == 0 and out.paused_s == 0 and sup.spawn.children[0].signals == []


def test_a_pause_longer_than_the_limit_stops_the_trial(tmp_path):
    clock = Clock()
    sup = make_supervisor(clock, supervise.Budget(5 * HOUR, clock=clock), lambda: "busy", max_pause_s=900)
    out = sup.run(["fake", "300"], {}, tmp_path, tmp_path / "p.log", 900)
    assert out.stopped == "pause" and signal.SIGCONT in sup.spawn.children[0].signals


def test_an_interrupted_run_stops_the_child(tmp_path):
    clock = Clock()
    sup = make_supervisor(clock, supervise.Budget(5 * HOUR, clock=clock))
    sup.abort.set()
    out = sup.run(["fake", "300"], {}, tmp_path, tmp_path / "i.log", 900)
    assert out.stopped == "interrupted" and signal.SIGTERM in sup.spawn.children[0].signals


def test_the_wait_before_a_trial_is_a_pause_and_gives_up_when_endless(tmp_path):
    clock = Clock()
    budget = supervise.Budget(5 * HOUR, clock=clock)
    sup = make_supervisor(clock, budget, busy_between(clock, (0, 120)))
    assert sup.wait_free() == pytest.approx(120) and budget.paused_s == pytest.approx(120) and budget.used() == 0
    endless = make_supervisor(clock, budget, lambda: "busy", max_pause_s=600)
    assert endless.wait_free() == -1.0


def test_the_whole_run_stops_at_five_hours_of_trial_time(tmp_path):
    trials = [trial("a", 2 * HOUR, cap_min=180), trial("b", 2 * HOUR, cap_min=180), trial("c", 2 * HOUR, cap_min=180),
              trial("d", 600)]
    runner, sup, clock = runner_for(tmp_path, trials, detector=None)
    rows = runner.run()
    status = [row["status"] for row in rows]
    assert status == ["passed", "passed", "stopped", "skipped"]
    assert rows[2]["stopped"] == "budget" and "5-hour" in rows[2]["reason"]
    assert "5-hour cap" in rows[3]["reason"]
    assert 5 * HOUR - 10 <= runner.budget.used() <= 5 * HOUR + 10
    assert "5 hours of trial time" in (tmp_path / "out" / "SUMMARY.md").read_text(encoding="utf-8")


def test_an_if_time_trial_runs_only_when_the_time_left_holds_its_cap(tmp_path):
    trials = [trial("a", 4 * HOUR, cap_min=250), trial("x", 1800, cap_min=40, if_time=True),
              trial("y", 600, cap_min=40, if_time=True, switches=("some.switch",)),
              trial("z", 600, cap_min=20, if_time=True), trial("c", 60, lane=plan.CPU, cap_min=5)]
    runner, sup, clock = runner_for(tmp_path, trials, detector=None)
    rows = {row["trial"]: row for row in runner.run()}
    assert [rows[name]["status"] for name in "axyzc"] == ["passed", "passed", "skipped", "passed", "passed"]
    assert rows["y"]["reason"].startswith(run_all.NO_TIME) and "its cap is 40 min" in rows["y"]["reason"]
    line = next(row for row in vd.read_all(tmp_path / "out") if row["switch"] == "some.switch")
    assert line["verdict"] == "not_measured" and run_all.NO_TIME in line["reason"]
    assert rows["c"]["ended"] <= rows["x"]["ended"]                  # after both lanes: the CPU lane ended first


def test_the_dry_run_shows_the_if_time_block_with_its_totals(tmp_path):
    ctx = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w", date="2026-12-11")
    text = run_all.render_plan(list(plan.PLAN), {}, ctx, 5.0)
    times = plan.estimate(plan.PLAN)
    block = text.index("-- if time remains")
    assert block < text.index(" llamacpp-calibration ") < text.index(" minimal-loop ") < text.index("\nCPU lane, beside")
    assert text.index(" pc8-openhands ") < block
    assert (f"about {times['if_time_expected_min']} min expected, {times['if_time_max_min']} min at most; with them "
            f"the run takes about {times['expected_min'] + times['if_time_expected_min']} min expected") in text


def test_paused_time_does_not_eat_the_five_hours(tmp_path):
    clock = Clock()
    trials = [trial("a", 4 * HOUR, cap_min=290), trial("b", 1800)]
    runner, sup, clock = runner_for(tmp_path, trials, clock=clock,
                                    detector=busy_between(clock, (600, 600 + 2.5 * HOUR)))
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed", "passed"]
    assert rows[0]["paused_s"] >= 2.5 * HOUR - 10 and clock.now > 6.9 * HOUR     # 7 h of wall time, 4.5 h of trials
    assert runner.budget.used() <= 5 * HOUR


def test_a_trial_with_its_own_staging_copy_gets_the_ports_free(tmp_path):
    class FakeStaging:
        started, starts, stops = False, 0, 0

        def start(self):
            self.starts += 1
            self.started = True
            return ""

        def stop(self):
            self.stops += 1
            self.started = False

    staging = FakeStaging()
    trials = [trial("a", 60, staging=True, needs=("staging",)), trial("oh", 60, own_staging=True),
              trial("b", 60, staging=True, needs=("staging",))]
    runner, _, _ = runner_for(tmp_path, trials, staging=staging)
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed"] * 3
    assert staging.starts == 2 and staging.stops >= 2        # stopped before "oh", started again for "b", stopped


def test_a_trial_needing_the_engine_starts_the_staging_copy_once(tmp_path):
    class FakeStaging:
        started, calls = False, 0

        def start(self):
            self.calls += 1
            self.started = True
            return ""

        def stop(self):
            self.stopped = True

    staging = FakeStaging()
    trials = [trial("a", 60), trial("b", 60, staging=True, needs=("staging",)),
              trial("c", 60, staging=True, needs=("staging",))]
    runner, _, _ = runner_for(tmp_path, trials, staging=staging)
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed"] * 3 and staging.calls == 1 and staging.stopped


# --------------------------------------------------------------------------- #
# Results, --resume, the summary
# --------------------------------------------------------------------------- #

def test_each_trial_writes_its_json_and_text_with_reduced(tmp_path):
    trials = [trial("a", 60, reduced="one round instead of two"), trial("b", 60, lane=plan.CPU)]
    runner, _, _ = runner_for(tmp_path, trials)
    runner.run()
    row = json.loads((tmp_path / "out" / "a.json").read_text(encoding="utf-8"))
    assert row["status"] == "passed" and row["reduced"] == "one round instead of two" and row["cap_min"] == 60
    assert "(reduced)" in (tmp_path / "out" / "a.txt").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "out" / "b.json").read_text(encoding="utf-8"))["lane"] == plan.CPU


def test_resume_skips_the_trials_done_and_runs_the_others_again(tmp_path):
    out = tmp_path / "out"
    first, _, _ = runner_for(tmp_path, [trial("a", 60)])
    first.run()
    summary.write_result(out, {"trial": "b", "item": "B", "title": "b", "lane": plan.GPU, "status": "skipped",
                               "reason": "docker-compose missing", "active_s": 0})
    results = summary.load_results(out)
    assert summary.done(results, "a") and not summary.done(results, "b")
    runner, sup, _ = runner_for(tmp_path, [trial("a", 60), trial("b", 60)], results=results)
    rows = runner.run()
    assert [command[-1] for command in sup.spawn.commands] == ["60"] and len(sup.spawn.commands) == 1
    assert [row["status"] for row in rows] == ["passed", "passed"]
    assert runner.budget.spent_before == pytest.approx(results["a"]["active_s"])
    again, sup2, _ = runner_for(tmp_path, [trial("a", 60)], results=summary.load_results(out), rerun=("a",))
    again.run()
    assert len(sup2.spawn.commands) == 1                                  # --rerun a: run again on purpose


def test_the_docker_smoke_is_skipped_with_the_install_command_and_the_run_goes_on(tmp_path):
    docker = next(t for t in plan.PLAN if t.id == "docker-smoke")
    fake_docker = plan.Trial(docker.id, docker.item, docker.title, plan.CPU, 25, 18, docker.checks,
                             lambda ctx: ["fake", "60"], needs=docker.needs)
    checks = {"docker_compose": {"ok": False, "detail": "compose"}}
    runner, _, _ = runner_for(tmp_path, [trial("a", 60, opens_cpu_lane=True), fake_docker, trial("z", 60)],
                              checks=checks)
    rows = runner.run()
    assert [row["status"] for row in rows] == ["passed", "skipped", "passed"]
    assert "sudo apt install docker-compose-v2" in rows[1]["reason"]
    assert "sudo apt install docker-compose-v2" in (tmp_path / "out" / "docker-smoke.txt").read_text(encoding="utf-8")


def test_the_summary_has_the_table_plain_words_and_the_claims_line(tmp_path):
    rows = [{"trial": "a", "item": "PC-5.1", "title": "techniques", "status": "passed", "reduced": "one round",
             "active_s": 600, "numbers": {"verdicts": {"carlegid/compact_rows": "keep"}}},
            {"trial": "b", "item": "PC-4.1", "title": "docker", "status": "skipped",
             "reason": "docker-compose-v2 is missing: install it with `sudo apt install docker-compose-v2`"},
            {"trial": "c", "item": "PC-7", "title": "project", "status": "failed", "text": "1/2 tasks done"}]
    path = summary.write_summary(tmp_path, rows, plan.SKIPPED_BY_OWNER, plan.PENDING_LATER, 900, 120, False)
    text = path.read_text(encoding="utf-8")
    assert ("| 1 | PC-5.1 | techniques | passed, reduced | one round | 10.0 min | "
            "verdicts: carlegid/compact_rows keep |") in text
    assert "| 2 | PC-4.1 | docker | skipped |" in text and "| 3 | PC-7 | project | failed |" in text
    assert "1 trial(s) passed, 1 failed, 1 skipped" in text and "PC-4.1 did not run: docker-compose-v2" in text
    assert "reduced runs are indications, not claims for docs/claims.md" in text.lower()
    assert "## Pending, later\n\n- none" in text and "cloud step" in text


def test_a_trial_that_measured_nothing_is_never_counted_as_passed(tmp_path):
    rows = [{"trial": "a", "item": "PERF-1c", "title": "next cut", "status": "not_measured",
             "reason": "", "text": "no summary call in the OFF arm"}]
    text = summary.write_summary(tmp_path, rows, plan.SKIPPED_BY_OWNER, plan.PENDING_LATER, 60, 0, False) \
        .read_text(encoding="utf-8")
    assert "0 trial(s) passed" in text and "1 trial(s) ran but measured nothing" in text
    assert "PERF-1c not_measured: no summary call in the OFF arm" in text
    assert not summary.done({"a": rows[0]}, "a")                     # --resume runs it again
    assert summary.short_text(rows[0]).startswith("PERF-1c next cut: not_measured")


# --------------------------------------------------------------------------- #
# The dry run and the collectors
# --------------------------------------------------------------------------- #

def test_the_dry_run_prints_plan_estimate_skips_pending_and_preconditions(monkeypatch, capsys, tmp_path):
    probes = {"model": {"ok": True, "detail": "qwen3.5:9b in Ollama"},
              "docker_compose": {"ok": False, "detail": "Docker with the compose plugin"},
              "base_model": {"ok": False, "detail": "Qwen3-1.7B folder"}}
    monkeypatch.setattr(plan, "preconditions", lambda ctx, root: probes)
    monkeypatch.setattr(run_all, "extra_preconditions", lambda module, ctx: {})       # no podman asked in a test
    assert run_all.main(["--dry-run", "--date", "test-dry"]) == 0
    text = capsys.readouterr().out
    order = [text.index(f" {t.id} ") for t in plan.gpu_trials()]
    assert order == sorted(order) and "Total: the GPU lane about" in text and "Hard stop: 5 h" in text
    assert "sudo apt install docker-compose-v2" in text and "pass --base-model DIR" in text
    assert "Pending, later:\n  - none" in text and "[MISSING] Docker" in text and "gpu-artifact-list" in text
    assert "REDUCED: one round, 20 steps" in text and "cannot show:" in text
    assert "judges 57 switch(es): " in text and "Switches judged: 186 by" in text
    assert "-- the CPU lane starts beside the next trial --" in text and "CPU lane, beside" in text
    # OFF-Q: the queue's order follows eval/off_status.yaml (each night's verdicts change it), so only its shape here
    assert "Measure queue (OFF-Q: value / cost to measure" in text
    assert re.search(r"\n   1\. [a-z0-9-]+ +value +\d+ / ~\d+ min = [\d.]+", text)
    assert not (run_all.ROOT / "data" / "trials" / "test-dry").exists()             # a dry run writes nothing
    with pytest.raises(SystemExit):
        run_all.main(["--dry-run", "--total-cap-h", "6"])


def test_only_runs_the_named_trials_and_the_decode_trial_is_in_the_plan(monkeypatch, capsys, tmp_path):
    """INF-7 + INF-8 (scripts/bench/inf7_decode_bench.py) is in the plan since 2026-12-11; --only still narrows."""
    decode = next(t for t in plan.PLAN if t.id == "inf7-decode")
    assert decode.lane == plan.GPU and decode.cap_min <= 15 and decode.quiet
    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "work", training_python="/py", base_model="/m")
    command = decode.command(ctx)
    assert Path(command[1]).is_file() and command[command.index("--model") + 1] == "/m"
    assert command[command.index("--rounds") + 1] == "1"
    probes = {name: {"ok": True, "detail": name} for name in ("base_model", "training_python")}
    monkeypatch.setattr(plan, "preconditions", lambda ctx, root: probes)
    assert run_all.main(["--dry-run", "--date", "test-dry", "--only", "inf7-decode"]) == 0
    text = capsys.readouterr().out
    assert "inf7-decode" in text and "pc51-techniques" not in text
    # 2026-12-23: the night run spent the whole 8-minute cap on the samples and the GGUF, which INF-7 never reads
    assert "Preparation: none needed by these trials (inf7-decode)" in text
    wall = re.search(r"Wall time to allow \(a scheduler's cap\): about ([\d.]+) min", text)
    assert wall and float(wall.group(1)) == 1.0 + plan.estimate((decode,))["max_min"]
    (ctx.out).mkdir(parents=True)
    result = {"arms": {"current": {"median_tok_s": 55.0}, "own": {"median_tok_s": 101.0}},
              "verdicts": {"INF-7": "KEEP", "INF-8": "DROP"}, "agreement": {"own_vs_current": 0.995}}
    (ctx.out / "inf7-decode.bench.json").write_text(json.dumps(result), encoding="utf-8")
    found = plan.collect_inf7(decode, ctx, 0, "")
    assert found["status"] == "passed" and found["numbers"]["tok_s"]["own"] == 101.0 and "INF-7 KEEP" in found["text"]


def test_the_collectors_read_the_key_numbers(tmp_path):
    ctx = plan.Ctx(out=tmp_path, work=tmp_path)
    pc51 = next(t for t in plan.PLAN if t.id == "pc51-techniques")
    lines = [{"backend": "carlegid", "technique": "baseline", "runs": 1, "step_s": 1.9, "verdict": ""},
             {"backend": "carlegid", "technique": "compact_rows", "runs": 1, "step_s": 1.7, "verdict": "keep"}]
    (tmp_path / "pc51-techniques.bench.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
    found = plan.collect_pc51(pc51, ctx, 0, "")
    assert found["status"] == "passed" and found["numbers"]["verdicts"]["carlegid/compact_rows"] == "keep"
    log = "$ smoke\nprogress\n" + json.dumps({"engine": "x", "ok": True, "results": [
        {"scenario": 9, "status": "PASS"}]}, indent=2)
    assert plan.collect_smoke(pc51, ctx, 0, log)["status"] == "passed"
    assert plan.collect_smoke(pc51, ctx, 0, log.replace("PASS", "SKIP"))["status"] == "failed"
    docker = plan.collect_docker(pc51, ctx, 0, "== teardown\n== PASSED in 734 s\n")
    assert docker["status"] == "passed" and docker["numbers"]["seconds"] == 734
    trial_common.write_facts(ctx.facts("x"), "failed", {"done": 1}, "one of two")
    x = plan.Trial("x", "X", "x", plan.GPU, 1, 1, "", lambda c: [])
    assert plan.collect_facts(x, ctx, 0, "") == {"status": "failed", "numbers": {"done": 1}, "text": "one of two"}
    review = {"summary": {"recall": 0.5, "found": 3, "seeds": 6, "fp_per_10_clean": 3.33,
                          "review_seconds": {"p50": 21.0}, "targets": {"met": False}, "by_kind": {}}}
    (tmp_path / "pc8-review-seeded.bench.json").write_text(json.dumps(review), encoding="utf-8")
    found = plan.collect_review(x, ctx, 0, "")
    assert found["status"] == "passed" and found["numbers"]["recall"] == 0.5 and "3/6" in found["text"]
    assert plan.collect_localization(x, ctx, 0, "")["status"] == "failed"          # nothing written
    (tmp_path / "pc8-localization.bench.json").write_text(json.dumps({"summary": {"hit@1": 0.8}}), encoding="utf-8")
    assert plan.collect_localization(x, ctx, 0, "")["numbers"]["summary"] == {"hit@1": 0.8}


def test_the_openhands_comparison_describes_both_arms_and_never_pulls():
    import importlib
    pilot = importlib.import_module("trial_openhands")
    described = {"carlegid": {"tasks": 2, "resolved": 1, "seconds_median": 300.0, "false_done": 0},
                 "openhands": {"tasks": 2, "resolved": 0, "seconds_median": 420.0}}
    text = pilot.summary_text(described, {"19_js_double_discount": {}, "07_rename_customer_client": {}})
    assert "carlegid 1/2 resolved" in text and "openhands 0/2 resolved" in text and "false done 0" in text
    assert pilot.summary_text({}, {}) == "no graded task"
    item = next(t for t in plan.PLAN if t.id == "pc8-openhands")
    assert "openhands_image" in item.needs and "pull" not in " ".join(item.command(plan.Ctx(out=Path("o"),
                                                                                          work=Path("w"))))
    assert "owner's OK" in plan.SKIP_TEXT["openhands_image"]


def test_the_openhands_trial_reads_the_numbers_the_ledger_recorded(tmp_path, monkeypatch):
    """The harness records through ledger.record ({"provenance", "data"}); a run that reached 'recorded' with both
    arms graded is a passed trial with its numbers (2026-12-12: read at the top level, so 'failed', none shown)."""
    import importlib
    from engine.maintenance.evaluation import ledger
    pilot = importlib.import_module("trial_openhands")
    summary = {"descriptive": {"carlegid": {"tasks": 4, "resolved": 1, "seconds_median": 240.0, "false_done": 0},
                               "openhands": {"tasks": 4, "resolved": 3, "seconds_median": 168.0}},
               "per_task": {"19_js_double_discount": {"carlegid": True, "openhands": True}}}
    work, public = tmp_path / "work", tmp_path / "public"

    real_run = subprocess.run

    def harness(command, **kwargs):                       # what coding_vs_openhands.py leaves at its end
        if not str(command[1]).endswith("coding_vs_openhands.py"):
            return real_run(command, **kwargs)            # the ledger's own `git` call
        run = command[command.index("--run") + 1]
        ledger.record("ca0-trials4", run, summary, summary, {"qwen3.5:9b": "d1", "image": "d2"},
                      private=tmp_path / "private", public=public)
        (work / "state.json").write_text(json.dumps({"phase": "recorded", "result": str(
            public / "ca0-trials4" / f"{run}.json")}), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(pilot.subprocess, "run", harness)
    monkeypatch.setattr(pilot.common, "finish_on_sigterm", lambda: None)
    facts = tmp_path / "pc8-openhands.facts.json"
    assert pilot.main(["--facts", str(facts), "--work", str(work)]) == 0
    written = json.loads(facts.read_text(encoding="utf-8"))
    assert written["status"] == "passed" and written["numbers"]["descriptive"] == summary["descriptive"]
    assert written["numbers"]["per_task"] == summary["per_task"] and "carlegid 1/4 resolved" in written["text"]
    state, result, found = pilot.read_result(work)
    assert state["phase"] == "recorded" and result.is_file() and found["descriptive"]["openhands"]["resolved"] == 3
    assert pilot.read_result(tmp_path / "nothing") == ({}, None, {})


# --------------------------------------------------------------------------- #
# The thin wrappers' own parts
# --------------------------------------------------------------------------- #

def test_the_team_trial_selects_its_tasks_arms_and_one_resume_probe():
    import team_vs_single as tvs
    import trial_team

    runs = trial_team.reduced_plan(tvs, budget_of={task: 1000.0 for task, _ in tvs.TASKS + tvs.EXTENDED})
    main = [run for run in runs if not run.resume]
    assert {run.task for run in main} == set(trial_team.TASKS) and len(main) == 6
    assert [(run.arm, run.resume) for run in runs if run.resume] == [("team", True)]
    assert {run.budget_s for run in runs} == {500.0}
    # the runner's reduction: one task, single against team, a quarter of the budget, the resume probe kept
    runs = trial_team.reduced_plan(tvs, budget_of={task: 900.0 for task, _ in tvs.TASKS + tvs.EXTENDED},
                                   tasks=("01_invoice_rounding",), arms=("single", "team"), scale=0.25)
    assert sorted((run.arm, run.resume) for run in runs) == [("single", False), ("team", False), ("team", True)]
    assert {run.budget_s for run in runs} == {225.0}
    assert not [run for run in trial_team.reduced_plan(tvs, budget_of={"01_invoice_rounding": 900.0},
                                                       tasks=("01_invoice_rounding",), arms=("single",))
                if run.resume]


def test_the_team_trial_reruns_a_run_yielded_to_a_live_chat():
    import trial_team

    class Guard:
        def __init__(self, yields):
            self.yields = list(yields)

        def task_started(self):
            return 0.0

        def row_fields(self, pause):
            return {"live_yielded": True} if self.yields.pop(0) else {}

    calls = []
    guarded = trial_team.Guarded(lambda run: calls.append(run) or {"passed": True}, Guard([True, False]))
    assert guarded("run") == {"passed": True} and len(calls) == 2 and guarded.yielded == 1


def test_the_wrappers_shared_helpers(tmp_path):
    assert trial_common.find_key({"started": {"structured": {"handle": "h1"}}}, "handle") == "h1"
    assert trial_common.find_key([{"a": 1}, {"b": {"handle": "h2"}}], "handle") == "h2"
    clock = Clock()
    states = iter(["chat", "chat", "chat", ""])
    events = []
    waited = trial_common.wait_while_busy(lambda: next(states), lambda: events.append("stop"),
                                          lambda: events.append("resume"), sleep=clock.sleep, poll_s=10)
    assert events == ["stop", "resume"] and clock.now == 20 and waited >= 0
    assert trial_common.wait_while_busy(lambda: "", None, None) == 0.0
    repo = trial_common.scratch_repo(tmp_path / "repo", {"a.py": "x = 1\n"})
    assert trial_common.git(repo, "log", "--oneline").count("\n") == 1
    with pytest.raises(SystemExit):
        trial_common.scratch_repo(repo, {"b.py": ""})                    # never over existing files
    with pytest.raises(SystemExit):
        trial_common.check_engine("http://127.0.0.1:8775")
    with pytest.raises(SystemExit):
        trial_common.check_engine("http://127.0.0.1:8780")


def test_the_guided_dataset_is_small_fixed_and_conversational(tmp_path):
    import trial_guided

    rows = trial_guided.dataset_rows()
    assert len(rows) == trial_guided.DATASET_ROWS and rows == trial_guided.dataset_rows()
    assert all([m["role"] for m in row["messages"]] == ["user", "assistant"] for row in rows)
    path = trial_guided.write_dataset(tmp_path / "data")
    assert len(path.read_text(encoding="utf-8").splitlines()) == trial_guided.DATASET_ROWS


def test_the_guided_run_is_stopped_and_resumed_while_the_gpu_is_busy():
    import trial_guided

    class Engine:
        def __init__(self):
            self.calls, self.views = [], iter([{"status": "running", "step": 40}, {"status": "finished", "step": 100,
                                                                                    "loss": 0.4}])

        def post(self, path, body=None):
            self.calls.append(("POST", path))
            return {}

        def get(self, path):
            return next(self.views)

    engine, clock = Engine(), Clock()
    busy = iter(["a chat", ""] + [""] * 10)
    guided = trial_guided.Guided(engine, "/base", busy=lambda: next(busy), sleep=clock.sleep)
    assert guided.follow_run("h") == "finished" and guided.numbers["step"] == 100
    assert ("POST", "/api/training/runs/h/stop") in engine.calls
    assert ("POST", "/api/training/runs/h/resume") in engine.calls
