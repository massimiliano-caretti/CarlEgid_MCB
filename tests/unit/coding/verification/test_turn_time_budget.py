"""
The verification of a coding turn under the time budget of its caller (engine/agents/strategy/turn_deadline.py): each
phase gets min(its own limit, what is left of the turn), a run stopped by it is "not finished", never the baseline,
never a regression, never a learned duration; without such a budget every number is the phase's own, as before.
"""

from __future__ import annotations

import asyncio
import time

from engine.agents.strategy.turn_deadline import NOT_FINISHED
from engine.coding.verification import intent_checks
from engine.coding.verification.properties import run as properties
from engine.coding.verification.session_report import Budget as PhaseBudget
from tests.unit.agents.strategy.test_turn_deadline import Budget
from tests.unit.coding.verification.test_verification_core import make_project, new_session

SLOW = "import time\n\n\ndef test_slow():\n    time.sleep(60)\n"


def test_the_phases_never_get_more_than_the_turn_has_left():
    plain, timed = PhaseBudget(300), PhaseBudget(300)
    timed.follow_turn(Budget(1000, 1200))
    phases = ("baseline", "impact", "final")
    assert [plain.allowance(p) for p in phases] == [timed.allowance(p) for p in phases] and not timed.clamped
    timed.follow_turn(Budget(60, 1200))
    assert timed.allowance("baseline") == 40 and timed.clamped
    assert timed.allowance("final") == 57                    # the answer is written: only the last moment is kept
    assert NOT_FINISHED in timed.cut_note(57)
    timed.follow_turn(Budget(5, 1200))
    assert timed.allowance("impact") == 0
    assert plain.cut_note(12) == "timed out after 12 s" and not plain.clamped


def baseline_of(tmp_path, turn, total=6.0, name="proj"):
    root = make_project(tmp_path / name, {"tests/test_slow.py": SLOW})
    session = new_session(root, tmp_path / f"{name}-session")
    session.budget = PhaseBudget(total / 0.4 if turn is None else 300)
    if turn is not None:
        session.budget.follow_turn(turn)
    asyncio.run(session.run_baseline(["calc.py"]))
    return session


def test_a_baseline_cut_by_the_turn_is_no_baseline_and_teaches_nothing(tmp_path):
    session = baseline_of(tmp_path, Budget(26, 1200))        # 6 s before the closing step
    assert session.baseline is None and session.baseline_state == "skipped"
    record = session.evidence.records[-1]
    assert record.timed_out and NOT_FINISHED in record.note and not session.evidence.baseline_failures
    assert not session._turn_failures
    assert not session.history.data["full_timeout"] and not session.history.data["full"]
    summary = session.evidence.summary_text().lower()
    assert "regression" not in summary and "passed" not in summary.replace("not passed", "")


def test_a_baseline_that_runs_over_its_own_limit_is_learned_as_before(tmp_path):
    session = baseline_of(tmp_path, None)
    record = session.evidence.records[-1]
    assert record.timed_out and record.note.startswith("timed out after")
    assert session.history.data["full_timeout"]


def test_the_session_follows_only_a_callers_budget(services, tmp_path):
    from types import SimpleNamespace

    from engine.agents.strategy import strategy_budget

    followed = []
    for seconds in (None, 120):
        session = SimpleNamespace(heavy_gate=None, budget=PhaseBudget(300))
        loop = SimpleNamespace(verification=session, _ctx=SimpleNamespace(), _trace=None)
        asyncio.run(strategy_budget.start_turn(services, loop, model_name="m", user_text="x", time_budget_s=seconds,
                                               started=time.monotonic()))
        followed.append(session.budget.turn is not None)
    assert followed == [False, True]


# --------------------------------------------------------------------------- #
# The commands of the request and the property checks
# --------------------------------------------------------------------------- #

def command_check(tmp_path, turn, code=0, output="ok"):
    from types import SimpleNamespace

    seen = []

    async def runner(command, root, seconds):
        seen.append(seconds)
        return code, output, ""

    context = SimpleNamespace(strategy_budget=turn, project_root=tmp_path, computer_access=True)
    original, intent_checks.screen_command = intent_checks.screen_command, lambda *_: ""
    try:
        check = asyncio.run(intent_checks._run_one("make check", "", context, tmp_path, runner))
    finally:
        intent_checks.screen_command = original
    return check, seen


def test_the_requests_commands_stop_with_the_turn(tmp_path):
    assert command_check(tmp_path, None)[1] == [intent_checks.CHECK_TIMEOUT_S]
    assert command_check(tmp_path, Budget(500, 600))[1] == [intent_checks.CHECK_TIMEOUT_S]
    check, seen = command_check(tmp_path, Budget(23, 600), -1, "Timed out after 20 seconds.")
    assert seen == [20] and check.status == intent_checks.NOT_RUN and check.timed_out and not check.blocking
    late, seen = command_check(tmp_path, Budget(4, 600))
    assert seen == [] and late.status == intent_checks.NOT_RUN and not late.blocking and "no time left" in str(late.reason)


def test_the_property_checks_stop_with_the_turn(tmp_path):
    from tests.unit.coding.verification import test_property_checks as P

    root = P.make_project(tmp_path)
    given = []

    async def runner(command, cwd, seconds):
        given.append(seconds)
        return await P.local_runner(command, cwd, seconds)

    def checks(turn):
        loop = P.Loop(P.REQUEST, P.make_session(root))
        loop.strategy_budget = turn
        return asyncio.run(properties.run_for_turn(loop, P.make_context(tmp_path, root), runner=runner))

    plain = checks(None)
    assert given == [70.0] and plain and plain[0].status != properties.NOT_RUN
    late = checks(Budget(5, 600))
    assert given == [70.0] and [c.status for c in late] == [properties.NOT_RUN]
    assert "no time left" in str(late[0].reason) and not late[0].blocking
    checks(Budget(40, 600))
    assert given[1] == 37.0
