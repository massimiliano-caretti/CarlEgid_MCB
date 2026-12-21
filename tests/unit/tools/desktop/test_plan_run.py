"""
DESK-11's runner (engine/tools/desktop/plan_run.py) on a FAKE desktop and a fake streaming model: the blocking
acceptance of the item, without a display.

  - an uncertain simulated send is checked against the program's witness BEFORE anything else and never repeated:
    not in the same plan, not in a re-plan; still uncertain -> the plan stops for the owner
  - a task ends "done" only when the independent checker agrees; a planner claiming done without evidence is refused
  - the overlap: the first step runs before the model has finished writing; the time gained against strictly
    sequential (write everything, then run) is measured
  - a stop while the model is writing: zero inputs after it
  - a line that is not a step stops the plan there; the re-plan bounds (attempts, seconds)
"""

from __future__ import annotations

import asyncio
import time

import pytest

from engine.tools.desktop import plan_run
from engine.tools.desktop.plan_run import Prepared, Ran, Runner, TurnPlan
from engine.tools.desktop.plan_turn import Relay, _Closed


@pytest.fixture(autouse=True)
def quick_witness(monkeypatch):
    monkeypatch.setattr(plan_run, "WITNESS_S", 0.05)


class App:
    def __init__(self):
        self.sent = 0
        self.inputs: list[str] = []
        self.shown: set[str] = {"Send", "Ready"}


class FakeDriver:
    """Send fails in the way the test says; every other click works. Every input is counted with its time."""

    def __init__(self, app: App, send: str = "ok", latency: float = 0.0, witness: bool = True, checker=None):
        self.app, self.send, self.latency, self.has_witness, self.checker = app, send, latency, witness, checker
        self.stop_flag = False
        self.events: list = []
        self.input_times: list[float] = []
        self.baseline: set = set()

    async def start(self):
        self.baseline = set(self.app.shown)

    def stopped(self):
        return self.stop_flag

    def journal(self, kind, **fields):
        self.events.append((kind, fields))

    async def prepare(self, step):
        return Prepared(step, "send" if step.label == "Send" else "", "confirm" if step.label == "Send" else "ask",
                        f"click|demo|{step.label}", "demo")

    async def run(self, prepared):
        step = prepared.step
        self.input_times.append(time.monotonic())
        self.app.inputs.append(step.label or step.keys or step.text)
        if self.latency:
            await asyncio.sleep(self.latency)
        if step.label != "Send":
            self.app.shown.add(f"after {step.label}")
            return Ran("done", ok=True, inputs=1, verified=True, detail="the window changed")
        if self.send == "ok":
            self.app.sent += 1
            self.app.shown.add(f"Sent: {self.app.sent}")
            return Ran("done", ok=True, inputs=1, verified=True, detail="the window changed")
        if self.send == "error_but_sent":                   # the helper timed out, the program did send
            self.app.sent += 1
            self.app.shown.add(f"Sent: {self.app.sent}")
        return Ran("error", ok=False, inputs=None, detail="TimeoutError: the helper did not answer")

    async def seen(self, text, seconds):
        return 0.0 if text in self.app.shown else None

    async def witness(self, prepared):
        return str(self.app.sent) if self.has_witness else None

    async def check(self, run):
        if self.checker is not None:
            return await self.checker(run)
        found = [s.label for s in run.expects if s.label in self.app.shown and s.label not in self.baseline]
        if not found:
            return None, "no evidence"
        return True, ", ".join(found)


async def stream(runner: Runner, lines: list[str], gap: float = 0.0, stop_after: int | None = None,
                 driver: FakeDriver | None = None) -> plan_run.PlanRun:
    runner.start()
    for number, line in enumerate(lines):
        if gap:
            await asyncio.sleep(gap)
        if stop_after is not None and number == stop_after:
            driver.stop_flag = True
        runner.line(line)
    runner.end_stream()
    return await runner.finish()


def run_plan(driver, lines, turn=None, **kwargs):
    turn = turn or TurnPlan()
    return turn, asyncio.run(stream(Runner(driver, turn, turn.new_run()), lines, driver=driver, **kwargs))


# --------------------------------------------------------------------------- #
# Acceptance: an uncertain send is never repeated
# --------------------------------------------------------------------------- #

def test_an_uncertain_send_stops_for_the_owner_and_nothing_after_it_runs():
    app = App()
    driver = FakeDriver(app, send="error_not_sent")
    turn, run = run_plan(driver, ['click "Compose"', 'click "Send"', 'click "Send"', 'click "Archive"', "done"])
    assert app.inputs == ["Compose", "Send"]                       # the second Send and Archive never ran
    assert run.halt == plan_run.ASK_OWNER and turn.sends == {"click|demo|Send": plan_run.UNCERTAIN}
    assert [r.status for r in run.results] == ["done", "uncertain", "not_run", "not_run", "not_run"]
    checks = [fields for kind, fields in driver.events if kind == "send_check"]
    assert checks and checks[0]["before"] == "0" and checks[0]["after"] == "0"    # checked before anything else
    assert "Never send it again" in plan_run.report(turn, run)
    assert turn.over()                                            # no re-plan after it: the owner checks


def test_a_re_plan_never_sends_an_uncertain_send_again():
    app = App()
    turn, first = run_plan(FakeDriver(app, send="error_not_sent"), ['click "Send"'])
    turn.runs[-1].halt = plan_run.REPLAN                           # even if the bounds let a re-plan run
    turn.max_attempts = 5
    driver = FakeDriver(app, send="ok")
    _, second = run_plan(driver, ['click "Send"', 'click "Next"'], turn)
    assert app.sent == 0 and app.inputs == ["Send"]               # one input in the whole turn
    assert second.halt == plan_run.REFUSED and "never sent twice" in second.reason


def test_an_uncertain_send_the_witness_shows_went_is_not_repeated_and_the_plan_goes_on():
    app = App()
    turn, run = run_plan(FakeDriver(app, send="error_but_sent"), ['click "Send"', 'click "Next"', "done"])
    assert app.sent == 1 and app.inputs == ["Send", "Next"]
    assert run.results[0].status == plan_run.SENT and "witness went from 0 to 1" in run.results[0].detail
    turn.runs[-1].halt, turn.max_attempts = plan_run.REPLAN, 5
    _, again = run_plan(FakeDriver(app, send="ok"), ['click "Send"'], turn)    # a later plan repeating it: refused
    assert app.sent == 1 and again.halt == plan_run.REFUSED


def test_an_uncertain_send_without_any_witness_stops_for_the_owner():
    app = App()
    turn, run = run_plan(FakeDriver(app, send="error_but_sent", witness=False), ['click "Send"', 'click "Next"'])
    assert run.halt == plan_run.ASK_OWNER and app.inputs == ["Send"]
    assert "no witness" in run.results[0].detail


def test_a_send_whose_change_is_promised_counts_only_when_it_is_shown():
    app = App()
    _, run = run_plan(FakeDriver(app, send="ok"), ['click "Send" -> "Sent: 1"', 'click "Next" -> "nowhere"'])
    assert run.results[0].status == plan_run.SENT and run.results[1].status == "failed"
    assert run.halt == plan_run.REPLAN


# --------------------------------------------------------------------------- #
# Acceptance: "done" only when the independent checker agrees
# --------------------------------------------------------------------------- #

def test_done_without_evidence_is_refused():
    _, run = run_plan(FakeDriver(App()), ['click "Send"', "done"])
    assert run.claimed_done and run.end == plan_run.UNVERIFIED and "no evidence" in run.evidence


def test_done_with_an_expectation_that_was_already_true_is_refused():
    _, run = run_plan(FakeDriver(App()), ['click "Send"', 'expect "Ready"', "done"])
    assert run.end == plan_run.UNVERIFIED


def test_done_counts_when_the_checker_agrees():
    turn, run = run_plan(FakeDriver(App()), ['click "Send"', 'expect "Sent: 1"', "done"])
    assert run.end == plan_run.DONE and "Sent: 1" in run.evidence
    assert "VERIFIED" in plan_run.report(turn, run)


def test_done_is_refused_when_the_programs_checker_disagrees():
    async def disagree(_run):
        return False, "the sent folder is empty"
    _, run = run_plan(FakeDriver(App(), checker=disagree), ['click "Send"', 'expect "Sent: 1"', "done"])
    assert run.end == plan_run.UNVERIFIED and "sent folder is empty" in run.evidence


def test_a_plan_without_done_is_incomplete_and_steps_after_done_never_run():
    app = App()
    _, run = run_plan(FakeDriver(app), ['click "A"'])
    assert run.end == plan_run.INCOMPLETE
    _, run = run_plan(FakeDriver(app), ["done", 'click "B"'])
    assert app.inputs == ["A"] and run.results[-1].status == "not_run"


# --------------------------------------------------------------------------- #
# Overlap, stop, bad lines, bounds
# --------------------------------------------------------------------------- #

def _timed(overlap: bool, gap: float, latency: float, steps: int) -> tuple[float, plan_run.PlanRun]:
    driver = FakeDriver(App(), latency=latency)
    turn = TurnPlan()
    runner = Runner(driver, turn, turn.new_run(), overlap=overlap)
    began = time.monotonic()
    run = asyncio.run(stream(runner, [f'click "S{n}"' for n in range(steps)], gap=gap))
    return time.monotonic() - began, run


def test_execution_starts_before_the_stream_ends_and_saves_time():
    overlapped, run = _timed(True, gap=0.06, latency=0.04, steps=6)
    sequential, run_seq = _timed(False, gap=0.06, latency=0.04, steps=6)
    assert run.executed == run_seq.executed == 6
    assert plan_run.overlap_ms(run) > 200                         # the first input long before the last line
    assert plan_run.overlap_ms(run_seq) <= 0                      # sequential: only after the whole reply
    assert sequential - overlapped > 0.15, (sequential, overlapped)   # ~5 of the 6 steps hidden behind the writing


def test_a_stop_while_the_model_writes_sends_nothing_after_it():
    app = App()
    driver = FakeDriver(app)
    turn, run = run_plan(driver, ['click "A"', 'click "B"', 'click "C"', "done"], gap=0.03, stop_after=1)
    assert app.inputs == ["A"] and run.halt == plan_run.STOPPED
    assert {r.status for r in run.results[1:]} == {"not_run"}


def test_an_aborted_turn_runs_nothing_queued():
    app = App()
    driver = FakeDriver(app, latency=0.05)
    turn = TurnPlan()
    runner = Runner(driver, turn, turn.new_run())

    async def go():
        runner.start()
        for label in "ABC":
            runner.line(f'click "{label}"')
        await asyncio.sleep(0.01)                                  # A is running
        runner.abort("the answer was stopped")
        runner.end_stream()
        return await runner.finish()
    run = asyncio.run(go())
    assert app.inputs == ["A"] and run.end == plan_run.STOPPED


def test_a_line_that_is_not_a_step_stops_the_plan_there():
    app = App()
    _, run = run_plan(FakeDriver(app), ['click "A"', "clik B", 'click "C"'])
    assert app.inputs == ["A"] and run.halt == plan_run.REPLAN and "not a step" in run.reason


def test_re_planning_is_bounded_in_attempts_and_time():
    now = [0.0]
    turn = TurnPlan(max_attempts=2, seconds=60, clock=lambda: now[0])
    turn.new_run()
    assert turn.over() == ""
    now[0] = 61
    assert "60 s" in turn.over()
    now[0] = 1
    turn.new_run()
    assert "2 plans" in turn.over()


def test_a_relay_past_the_bounds_runs_nothing():
    app = App()
    turn = TurnPlan(max_attempts=1)
    turn.new_run().reported = True
    relay = Relay(context=None, turn=turn)

    async def go():
        relay.feed('```desk\nclick "A"\ndone\n```\n')
        return await relay.finish()
    run = asyncio.run(go())
    assert isinstance(relay.runner.driver, _Closed) and app.inputs == [] and run.halt == plan_run.LIMIT
    assert {r.status for r in run.results} == {"not_run"}


def test_a_send_stopped_during_its_input_counts_as_uncertain():
    class Stopping(FakeDriver):
        async def run(self, prepared):
            self.app.inputs.append(prepared.step.label)
            raise plan_run.StepError("the desktop session stopped: double_escape", plan_run.STOPPED)
    app = App()
    turn, run = run_plan(Stopping(app), ['click "Send"', 'click "Next"'])
    assert app.inputs == ["Send"] and run.halt == plan_run.STOPPED
    assert turn.sends == {"click|demo|Send": plan_run.UNCERTAIN} and run.results[0].status == plan_run.UNCERTAIN
