"""
Quality after delivery (EV-7, engine/agents/runs/delivery_outcome.py):

  - pure: a later turn reopens an earlier one only with a shared file AND a shared failure, within the window, once;
    "reopened" is final, an acceptance can be withdrawn, no signal stays unknown (never a success);
  - the store: record() marks the reopened entries, after_delivery() once, the summary's counts and coverage, an
    entry without the new fields reads as unknown (written by the previous version);
  - THROUGH THE CHATRUNNER: an unrelated later edit of the same file is not "reopened", a regenerate of the same
    request is, the same failing test coming back in the same file is; a thumbs up accepts, a temporary chat's rating
    changes nothing; the selector counts a reopened turn as not verified.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.runs import delivery_outcome as do, solution_cost as sc
from engine.agents.strategy.selector import scoring


@pytest.fixture(autouse=True)
def fresh_stores():
    sc.forget_stores()
    yield
    sc.forget_stores()


def entry(run_id, at, files=("f1",), failures=("e1",), outcome="accepted", **extra):
    return {"run_id": run_id, "at": at, "outcome": outcome, "seconds": 10.0,
            do.EVIDENCE: {"files": list(files), "failures": list(failures)}, **extra}


# --------------------------------------------------------------------------- #
# Pure rules
# --------------------------------------------------------------------------- #

def test_only_the_same_files_and_the_same_failure_reopen():
    earlier = entry("a", 1000.0)
    assert do.reopened_by([earlier], entry("b", 2000.0)) == [earlier]
    assert do.reopened_by([earlier], entry("b", 2000.0, failures=("other",))) == []        # unrelated edit
    assert do.reopened_by([earlier], entry("b", 2000.0, failures=())) == []                # no failure met
    assert do.reopened_by([earlier], entry("b", 2000.0, files=("f2",))) == []              # another file
    late = 1000.0 + do.REOPEN_WINDOW_S + 1
    assert do.reopened_by([earlier], entry("b", late)) == []                               # outside the window
    assert do.reopened_by([entry("a", 1000.0, outcome="no_change")], entry("b", 2000.0)) == []   # nothing delivered


def test_each_outcome_is_counted_once_and_no_signal_is_unknown():
    item = entry("a", 1.0)
    assert do.outcome_of(item) == "unknown"
    assert do.set_outcome(item, do.ACCEPTED, do.RATED_UP) is True
    assert do.set_outcome(item, do.ACCEPTED, do.RATED_UP) is False                       # once
    assert do.withdraw_acceptance(item) is True and do.outcome_of(item) == "unknown"
    assert do.set_outcome(item, do.REOPENED, do.REGENERATED) is True
    assert do.set_outcome(item, do.ACCEPTED, do.RATED_UP) is False                       # reopened is final
    assert do.withdraw_acceptance(item) is False and do.outcome_of(item) == do.REOPENED
    assert do.reopened_by([item], entry("b", 2.0)) == []                                 # never counted twice
    rows = [item, entry("b", 1.0, after_delivery={"outcome": "accepted"}), entry("c", 1.0),
            entry("d", 1.0, outcome="interrupted")]
    assert do.counts(rows) == {"accepted": 1, "reopened": 1, "unknown": 1, "coverage": 0.667}


def test_failures_are_normalised_and_hashed():
    events = [{"kind": "test", "ok": False, "failing": ["tests/test_calc.py::test_empty"]},
              {"kind": "tool", "ok": False, "output_head": "ZeroDivisionError: division by zero (line 12)"},
              {"kind": "tool", "ok": False, "denied": True, "output_head": "ValueError: refused"},
              {"kind": "test", "ok": True, "failing": ["tests/test_calc.py::test_other"]}]
    found = do.failures_of(events, "It crashes again:\nZeroDivisionError: division by zero (line 40)")
    assert found == ["error:ZeroDivisionError: division by zero (line N)", "test:tests/test_calc.py::test_empty"]
    assert do.failures_of([], "Error handling in calc.py looks wrong") == []              # a word, not an error
    loop = type("Loop", (), {"modified_files": ["/tmp/carlegid-fake-project/calc.py"]})()
    made = do.delivered(loop, events)
    assert len(made["files"]) == 1 and all(len(h) == 12 for h in made["files"] + made["failures"])
    assert "calc" not in str(made)                                                       # hashes, never paths


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

def test_the_store_marks_reopened_entries_and_reads_old_entries(tmp_path):
    store = sc.SolutionCostStore(tmp_path / sc.STATS_FILE)
    store.record({"run_id": "old", "at": 1.0, "outcome": "accepted", "seconds": 5.0})    # the previous version's entry
    store.record(entry("a", 100.0))
    assert store.record(entry("b", 200.0)) == ["a"]
    assert store.record(entry("c", 300.0)) == ["b"]                                      # "a" is not counted again
    again = sc.SolutionCostStore(tmp_path / sc.STATS_FILE)
    rows = {row["run_id"]: row for row in again.entries()}
    assert do.outcome_of(rows["old"]) == "unknown" and do.outcome_of(rows["a"]) == do.REOPENED
    assert rows["a"][do.FIELD]["reason"] == do.SAME_FAILURE and do.outcome_of(rows["c"]) == "unknown"
    assert again.after_delivery("c", do.ACCEPTED, do.RATED_UP) is True
    assert again.after_delivery("c", do.ACCEPTED, do.RATED_UP) is False
    assert again.after_delivery("missing", do.ACCEPTED, do.RATED_UP) is False
    summary = sc.summary(again.entries())["after_delivery"]
    assert summary == {"accepted": 1, "reopened": 2, "unknown": 1, "coverage": 0.75}


def test_the_selector_counts_a_reopened_turn_as_not_verified():
    rows = [{"outcome": "accepted", "seconds": 3600, "arms": {"route": "normal"}, "after_delivery": "unknown"},
            {"outcome": "accepted", "seconds": 3600, "arms": {"route": "normal"}, "after_delivery": "reopened"},
            {"outcome": "failed", "seconds": 3600, "arms": {"route": "normal"}, "after_delivery": "accepted"}]
    score = scoring.buckets(rows)["route"]["normal"]
    assert (score.turns, score.verified, score.per_hour) == (3, 1, 0.33)


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def play(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import (BUGGY, FIRST, FIXED, MODEL, call, make_project,
                                                                runner_with_small_model)
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    done = {"message": {"content": "Fixed average() in calc.py; the tests pass."}, "done": True}
    fix = [call("run_tests"), call("read_file", path="calc.py"), call("write_file", path="calc.py", content=FIXED),
           call("run_tests"), done]
    note = [call("read_file", path="calc.py"),
            call("write_file", path="calc.py", content=FIXED + "\n# Mean of the values.\n"), call("run_tests"), done]

    async def turn(conversation, message, script, **options):
        fake.scripts = list(script)
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message, model=MODEL,
                                                       language="en", verification="light", **options)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return runner.task_store.latest_run(conversation["id"])["id"]

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        first = await turn(conversation, FIRST, fix)
        unrelated = await turn(conversation, "Add a comment to average() in calc.py", note)
        regenerated = await turn(conversation, "", note, regenerate=True)
        (project / "calc.py").write_text(BUGGY)                       # the same bug is back
        again = await turn(conversation, "average() fails on an empty list again in calc.py", fix)
        return conversation, [first, unrelated, regenerated, again]

    conversation, runs = asyncio.run(scenario())
    return runner, conversation, runs


def test_through_the_chat_runner(services, tmp_path):
    from engine.agents.runs import trajectory_labels as tl

    services.settings.agent.trajectory_labels = True
    runner, conversation, (first, unrelated, regenerated, again) = play(services, tmp_path)
    rows = {row["run_id"]: row for row in sc.store_for(services).entries()}
    assert set(rows) == {first, unrelated, regenerated, again}, rows
    assert rows[first]["outcome"] == sc.ACCEPTED and rows[first][do.EVIDENCE]["failures"]
    # the unrelated later edit of the same file did not reopen the first turn; the regenerate reopened the second
    assert do.outcome_of(rows[unrelated]) == do.REOPENED and rows[unrelated][do.FIELD]["reason"] == do.REGENERATED
    # the same failing test came back in the same file: the first turn is reopened now, once
    assert do.outcome_of(rows[first]) == do.REOPENED and rows[first][do.FIELD]["reason"] == do.SAME_FAILURE
    assert do.outcome_of(rows[regenerated]) == "unknown" and do.outcome_of(rows[again]) == "unknown"
    assert runner.task_store.state(first)[tl.PART]["after_delivery"] == do.REOPENED

    # A thumbs up on the last answer accepts its turn; removing it withdraws the acceptance
    services.task_store = runner.task_store
    answer = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "assistant"][-1]
    assert do.on_rating(services, answer, "up") is True
    assert do.outcome_of({**sc.store_for(services).entries()[-1]}) == do.ACCEPTED
    assert runner.task_store.state(again)[tl.PART]["after_delivery"] == do.ACCEPTED
    assert do.on_rating(services, answer, None) is True
    assert do.outcome_of(sc.store_for(services).entries()[-1]) == "unknown"
    assert "after_delivery" not in runner.task_store.state(again)[tl.PART]

    # A temporary chat's rating changes nothing
    temporary = services.conversations.create_conversation(model="m-small", temporary=True)
    assert do.on_rating(services, {"conversation_id": temporary["id"], "seq": 1}, "up") is False


def test_signals_never_raise():
    assert do.on_rating(None, {}, "up") is False
    assert do.on_accepted_point(None, "chat", 1) is False
    assert do.on_regenerated(None, None, "run") is False
