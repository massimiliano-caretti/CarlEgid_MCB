"""
The seconds left of a turn with a time budget from its caller (engine/agents/strategy/turn_deadline.py) and the tools
that wait: scripts, commands, test runs. Both directions: with a deadline nothing takes the closing step's time and a
run stopped by it proves nothing; without one (every normal chat) each limit is the tool's own, the same object.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.agents.strategy import turn_deadline as T
from engine.tools.code.execution import RunPythonTool, RunShellTool
from engine.tools.code.tests import RunTestsTool
from tests.unit.tools.files.test_coding_line_range_edit import make_context

LOOP = "while True:\n    pass\n"


class Budget:
    def __init__(self, left: float, total: float = 300.0, source: str = "request", gen_tps: float = 0.0):
        self.left, self.budget_s, self.budget_source, self.gen_tps = left, total, source, gen_tps

    def remaining(self):
        return self.left

    def speeds(self):
        return SimpleNamespace(gen_tps=self.gen_tps) if self.gen_tps else None


class Clock(Budget):
    """A budget that really runs out."""

    def __init__(self, left: float, total: float = 300.0):
        super().__init__(left, total)
        self.end = time.monotonic() + left

    def remaining(self):
        return max(0.0, self.end - time.monotonic())


def under(budget):
    return SimpleNamespace(strategy_budget=budget)


# --------------------------------------------------------------------------- #
# The arithmetic
# --------------------------------------------------------------------------- #

def test_a_command_gets_a_share_of_the_time_left_only_under_a_real_deadline():
    assert T.limit(under(Budget(250)), 300, share=T.SCRIPT_SHARE).seconds == 100
    assert T.limit(under(Budget(100_000)), 300, share=T.SCRIPT_SHARE) == T.Limit(300)          # never longer than its own
    for holder in (SimpleNamespace(), under(None), under(Budget(10, source="soft")), under(Budget(10, total=0))):
        limit = T.limit(holder, 300, share=T.SCRIPT_SHARE)
        assert limit == T.Limit(300) and not limit.too_short and not limit.cut(-1, "Timed out after 300 seconds")
        assert T.left(holder) is None and not T.over(holder) and T.step_seconds(holder) is None
        assert T.tool_seconds(holder) is None and T.question(holder, 700) == T.Question(700)


def test_the_floor_of_the_share_never_takes_the_closing_step():
    assert T.limit(under(Budget(60)), 300, share=T.SCRIPT_SHARE).seconds == T.FLOOR_S         # 24 s of share: the floor
    assert T.limit(under(Budget(45)), 300, share=T.SCRIPT_SHARE).seconds == 25                # the closing step wins
    late = T.limit(under(Budget(22)), 300, share=T.SCRIPT_SHARE)
    assert late.seconds == 2 and late.too_short
    assert T.limit(under(Budget(0)), 300, share=T.SCRIPT_SHARE).seconds == 0
    for left in range(0, 400, 7):
        for share in (T.SCRIPT_SHARE, T.TESTS_SHARE, 1.0):
            assert T.limit(under(Budget(left)), 900, share=share).seconds <= max(0, left - 20)


def test_a_short_own_limit_is_not_a_clamped_one():
    limit = T.limit(under(Budget(100)), 5, share=T.SCRIPT_SHARE)
    assert limit == T.Limit(5) and not limit.cut(-1, "Timed out after 5 seconds")      # its own time-out: as before


@pytest.mark.parametrize("total, rate, seconds", [
    (300, 0, 20.0),              # speed not known: about 20 s
    (30, 0, 3.0),                # a tiny budget: scaled
    (600, 120, 3 + 5 + 350 / 120),
    (600, 25, 3 + 5 + 350 / 25),
    (600, 9, 30.0),              # slow: the longest closing step
    (600, 2, 8.0),               # too slow to write a report at all: only the code's own lines, less is kept
])
def test_the_time_kept_for_the_closing_step(total, rate, seconds):
    assert T.closing_s(Budget(total, total, gen_tps=rate)) == pytest.approx(seconds)


def test_the_closing_report_is_the_models_only_when_it_fits():
    assert T.report_tokens(under(Budget(20, 600, gen_tps=30))) == 350
    assert T.report_tokens(under(Budget(20, 600, gen_tps=2))) == 0         # 24 tokens are no report
    assert T.report_tokens(under(Budget(4, 600, gen_tps=30))) == 0
    assert T.report_tokens(under(Budget(20, 600))) == 0                    # speed unknown: the code writes it
    assert T.question(under(Budget(20, 600, gen_tps=30)), 700) is None     # any other question: not in this time


def test_a_delegated_run_ends_with_the_turn_and_a_background_one_does_not():
    turn = SimpleNamespace(main_loop=under(Budget(50)))
    assert T.left(SimpleNamespace(_ctx=SimpleNamespace(delegation=turn))) == 50
    turn.outlives_turn = True
    assert T.left(SimpleNamespace(_ctx=SimpleNamespace(delegation=turn))) is None


def test_a_budget_that_cannot_be_read_is_no_deadline():
    broken = Budget(50)
    broken.remaining = lambda: 1 / 0
    assert T.left(under(broken)) is None and T.limit(under(broken), 9) == T.Limit(9)


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    return root


def under_deadline(services, project, monkeypatch, left):
    monkeypatch.setattr(T, "FLOOR_S", 1.0)
    context = make_context(services, project)
    context.strategy_budget = Budget(left, left)
    return context


def test_an_endless_loop_leaves_time_to_correct_it(services, project, monkeypatch):
    context = under_deadline(services, project, monkeypatch, 8)
    result = asyncio.run(RunPythonTool().run({"code": LOOP}, context))
    assert not result.ok and "Timed out after 3" in result.output and "endless loop" in result.output
    assert T.NOT_FINISHED in result.output and "neither passed nor failed" in result.output
    done = asyncio.run(RunPythonTool().run({"code": "print(6 * 7)"}, context))
    assert done.ok and "42" in done.output and "time limit" not in done.output


def test_a_test_run_cut_by_the_turn_is_neither_passed_nor_failed(services, project, monkeypatch):
    from engine.agents.loop.progress import tests_ran
    from engine.coding.verification.evidence import EvidenceLog

    (project / "calc.py").write_text("def add(a, b):\n    while True:\n        pass\n")
    context = under_deadline(services, project, monkeypatch, 14)
    result = asyncio.run(RunTestsTool().run({}, context))
    assert not result.ok and result.output.startswith(f"Tests {T.NOT_FINISHED}"), result.output
    assert "passed," not in result.output and "FAILED" not in result.output and "endless loop" in result.output
    record = result.test_record
    assert record.timed_out and record.exit_code == -1 and not record.failing() and record.note == T.NOT_FINISHED
    assert not tests_ran(services, result, denied=False)                    # the red / green state stays what it was
    log = EvidenceLog()
    log.record(record)
    assert not record.passed and "passed" not in log.summary_text().lower().replace("not passed", "")


def test_a_test_run_that_fits_is_reported_as_always(services, project, monkeypatch):
    from engine.agents.loop.progress import tests_ran

    context = under_deadline(services, project, monkeypatch, 120)
    result = asyncio.run(RunTestsTool().run({}, context))
    assert result.ok and "1 passed" in result.output and tests_ran(services, result, denied=False)
    (project / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    red = asyncio.run(RunTestsTool().run({}, context))
    assert not red.ok and "1 failed" in red.output and tests_ran(services, red, denied=False)


def test_nothing_starts_in_the_closing_steps_time(services, project, monkeypatch):
    context = make_context(services, project)
    context.strategy_budget = Budget(21)
    ran = project / "ran.txt"
    tests = asyncio.run(RunTestsTool().run({}, context))
    assert tests.output.startswith(f"Tests {T.NOT_STARTED}") and tests.proves_nothing and not tests.ok
    for tool, arguments in ((RunPythonTool(), {"code": f"open({str(ran)!r}, 'w')"}),
                            (RunShellTool(), {"command": f"touch '{ran}'"})):
        result = asyncio.run(tool.run(arguments, context))
        assert not result.ok and T.NOT_STARTED in result.output and "Exit code: -1" in result.output
    assert not ran.exists()


def test_a_command_that_asks_for_its_own_time_gets_it_but_the_closing_step(services, project, monkeypatch):
    from engine.tools.code import execution

    seen = []

    async def fake(plan, argv, cwd, timeout_s, **options):
        seen.append(timeout_s)
        return SimpleNamespace(code=0, output="ok", note=lambda: "", deletion_note="", report=None)

    monkeypatch.setattr(execution, "run_sandboxed", fake)
    context = make_context(services, project)
    services.settings.agent.command_timeout_s = 300
    limits = []
    for budget in (None, Budget(200)):
        context.strategy_budget = budget
        for arguments in ({}, {"timeout_s": 170}, {"timeout_s": 900}):
            seconds = execution.call_timeout(arguments, 300)
            limits.append(execution.turn_limit(context, seconds, bool(arguments.get("timeout_s"))).seconds)
    assert limits == [300, 170, 900, 80, 170, 180]


def test_a_shell_session_command_stops_with_the_turn(services, project, monkeypatch):
    from engine.tools.code.shell_session import ShellSessionTool

    context = under_deadline(services, project, monkeypatch, 10)
    result = asyncio.run(ShellSessionTool().run({"action": "run", "command": "sleep 60"}, context))
    assert not result.ok and T.NOT_FINISHED in result.output and "Exit code: -1" in result.output, result.output
    context.strategy_budget = Budget(21)
    late = asyncio.run(ShellSessionTool().run({"action": "run", "command": "echo hi"}, context))
    assert not late.ok and T.NOT_STARTED in late.output


# --------------------------------------------------------------------------- #
# The phases that start more work
# --------------------------------------------------------------------------- #

def test_no_round_or_reminder_starts_with_only_the_closing_step_left():
    from engine.agents.strategy.fix_round_budget import fix_round_late, out_of_time

    assert out_of_time(under(None)) == "" and out_of_time(under(Budget(100))) == ""
    assert out_of_time(under(Budget(5, source="soft"))) == ""
    assert T.NOT_STARTED in out_of_time(under(Budget(30)))
    assert T.NOT_STARTED in fix_round_late(under(Budget(30)))


def test_the_safe_mode_leaves_the_loop_its_time(monkeypatch):
    from engine.coding.strategies import agentless_time as A

    assert A.allowance(under(None), 600) == 600 and A.allowance(under(Budget(5, source="soft")), 600) == 600
    assert A.allowance(under(Budget(300)), 600) == 140                       # half of what is left before the closing
    assert A.allowance(under(Budget(300)), 90) == 90
    assert A.allowance(under(Budget(90)), 600) == 0                          # 35 s: not started

    async def answer(holder, seconds):
        async with A.answer_time(holder):
            await asyncio.sleep(seconds)
            return "text"

    assert asyncio.run(answer(under(None), 0)) == "text"
    assert asyncio.run(answer(under(Budget(100)), 0)) == "text"
    with pytest.raises(A.OutOfTime):                                         # not asked: 5 s before the closing step
        asyncio.run(answer(under(Budget(25)), 0))
    monkeypatch.setattr(A, "MIN_ANSWER_S", 0.1)
    with pytest.raises(A.OutOfTime):                                         # stopped while it is being written
        asyncio.run(answer(under(Budget(20.3)), 30))


def test_an_own_timeout_of_the_client_is_not_the_end_of_the_turn():
    from engine.coding.strategies import agentless_time as A

    async def broken():
        async with A.answer_time(under(Budget(200))):
            raise TimeoutError("the server did not answer")

    with pytest.raises(TimeoutError, match="did not answer"):
        asyncio.run(broken())


def test_a_run_of_a_copy_stopped_by_the_turn_is_no_verdict(services, project, monkeypatch):
    from engine.agents.specialists.arena_runner import run_worktree_tests
    from engine.coding.strategies import agentless_time as A

    context = make_context(services, project)
    plain = asyncio.run(run_worktree_tests(context, project, "", ""))
    assert plain["passed"] == 1 and "proves_nothing" not in plain
    A.check({"": plain, "none": None})
    (project / "calc.py").write_text("def add(a, b):\n    return b + a\n")       # changed: no answer from the last run
    context.strategy_budget = Budget(21)
    late = asyncio.run(run_worktree_tests(context, project, "", ""))
    assert (late["failed"], late["errors"]) == (0, 0) and late["proves_nothing"]
    with pytest.raises(A.OutOfTime):
        A.check({"": late})


def test_the_safe_mode_stops_with_the_turn_and_patches_nothing(services, tmp_path, monkeypatch):
    """The tests of the unchanged code never end: no baseline, so no patch can be called better than it."""
    from engine.coding.strategies import agentless, agentless_time
    from tests.unit.agents.loop import test_agentless_and_best_state as S

    project = S.make_project(tmp_path / "proj")
    endless = "import time\nfrom calc import mul\n\n\ndef test_mul():\n    time.sleep(60)\n    assert mul(2, 3) == 6\n"
    (project / "test_calc.py").write_text(endless)
    fake = S.PatchModel([S.patch("    return a - b", "    return a + b")] * 4)
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    loop, _ = S.make_loop(services, project)
    loop.strategy_budget = Clock(12, 60)
    assert asyncio.run(agentless.run_safe_mode(loop, S.BUG)) is None and not fake.prompts          # too little: not started
    monkeypatch.setattr(agentless_time, "MIN_RUN_S", 1.0)
    monkeypatch.setattr(agentless_time, "MIN_ANSWER_S", 1.0)
    monkeypatch.setattr(T, "FLOOR_S", 2.0)
    loop.strategy_budget = Clock(26, 60)
    result = asyncio.run(agentless.run_safe_mode(loop, S.BUG))
    assert loop.strategy_budget.remaining() > 0
    assert result is not None and not result.applied and "time" in result.reason, result
    assert "return a - b" in (project / "calc.py").read_text() and services.worktrees.list() == []


@pytest.mark.parametrize("budget, runs, timeout", [
    (None, True, None), (Budget(5, source="soft"), True, None), (Budget(5000, 6000), True, None),
    (Budget(330, 6000), True, 310.0), (Budget(70, 6000), False, None)])
def test_best_of_n_starts_only_what_the_turn_has_time_for(services, monkeypatch, budget, runs, timeout):
    from engine.agents.strategy import best_of_n

    started = []

    async def fake(context, task, count, base, **options):
        started.append(options.get("timeout_s"))

    async def no_gpu(_services):
        return False

    monkeypatch.setattr(best_of_n, "run_best_of_n", fake)
    monkeypatch.setattr(best_of_n, "gpu_available", no_gpu)
    monkeypatch.setattr(best_of_n, "adaptive_attempts", lambda *_: 2)
    services.settings.agent.best_of_n_max_s = 1800
    loop = SimpleNamespace(strategy_budget=budget, _trace=SimpleNamespace(event=lambda *a, **k: None), steps=4)
    asyncio.run(best_of_n._run_full(services, services.settings.agent, loop, SimpleNamespace(), task="t", final_text="",
                                    effort="heavy", difficulty_score=None, turn_seconds=100, why="effort", base=[],
                                    attempts=None))
    assert started == ([timeout] if runs else [])
