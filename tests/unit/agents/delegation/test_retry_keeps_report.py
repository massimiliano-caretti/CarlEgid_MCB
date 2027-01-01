"""
The acceptance retry of a domain agent's run (engine/agents/delegation/accept_run.py), from the profile of 2026-11-22
(scripts/bench/profile_runs.py --delegation): a run FINISHED with a report its own report_check refused (rows, the
chance and a line its tools had already written were left out); the retry note said "fix them with your tools", the
run searched again for its 5 retry steps and came back "stopped at its step limit", its finished report replaced.

  - a problem found only by the report check gets the rewrite note (no new tool calls), never "with your tools";
  - a retry that stops without fixing anything keeps the finished report (kept_outcome);
  - agent.delegation_rewrite_retry (off): the retry is ONE tool-free rewrite, also with fast effort;
  - old records: a "step_limit" with steps left was the chat turn's time (offers.stop_status);
  - agent.delegation_wrap_up_note (off): a run delegated from a chat turn is told the turn's time is nearly over.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import call
from tests.unit.agents.delegation.test_delegation import _context, _turn_state

LINE = "TOTAL 7"
MISSING = "the report leaves out the TOTAL line the tool wrote"


def _check(report: str, outputs: list[str]) -> list[str]:
    return [] if LINE in report else [MISSING]


@pytest.fixture()
def checked_agent():
    from engine.domains.framework import registry
    from engine.domains.framework.spec import DomainAgent

    agent = registry.register(DomainAgent(name="tcheck", label="Tcheck", description="tcheck test agent",
                                          triggers=("zztcheckzz",), tools=("read_file",), report_check=_check))
    yield agent
    registry.unregister("tcheck")


def _files(services, project, count: int) -> list[dict]:
    services.settings.agent.specialists = {"tcheck": {"max_steps": 2}}
    services.permissions.set_policy("read_file", "auto")
    reads = []
    for index in range(count):
        path = project / f"n{index}.txt"
        path.write_text(f"note {index}", encoding="utf-8")
        reads.append(call("read_file", path=str(path)))
    return reads


def _answer(text: str) -> dict:
    return {"message": {"content": text}, "done": True}


def _run(services, project, turn):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    return asyncio.run(run_specialist_outcome("tcheck", "read the note and report", _context(services, project, turn),
                                              accept=True))


def _notes(seen, start) -> str:
    return json.dumps([item["messages"] for item in seen[start:]], ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Always on: the note and the kept report
# --------------------------------------------------------------------------- #

def test_a_retry_that_stops_keeps_the_finished_report(services, tmp_path, monkeypatch, checked_agent):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    reads = _files(services, project, 5)
    fake.scripts = [reads[0], _answer("Report without the line."), *reads[1:]]   # the retry only reads (4 steps)
    start = len(seen)
    outcome = _run(services, project, _turn_state(effort="normal"))
    assert outcome.status == "finished" and outcome.retried and outcome.accepted is False
    assert outcome.report == "Report without the line." and outcome.tool_calls == 5
    assert outcome.problems[0] == MISSING and outcome.problems[-1].startswith("its retry stopped before it fixed them")
    assert "DONE BUT NOT ACCEPTED" in outcome.header()
    notes = _notes(seen, start)
    assert "do NOT call tools again" in notes and "Fix these problems now with your tools" not in notes


def test_a_retry_that_fixes_the_report_is_kept(services, tmp_path, monkeypatch, checked_agent):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    reads = _files(services, project, 1)
    fake.scripts = [reads[0], _answer("Report without the line."), _answer(f"Report with {LINE}.")]
    outcome = _run(services, project, _turn_state(effort="normal"))
    assert outcome.status == "finished" and outcome.retried and outcome.accepted is True
    assert outcome.report == f"Report with {LINE}." and outcome.problems == []


def test_missing_work_keeps_the_note_with_tools():
    from engine.agents.delegation.acceptance import retry_note

    assert "with your tools (you have 5 more steps)" in retry_note(["it stopped at its step limit"], 5)
    assert "do NOT call tools again" in retry_note([MISSING], 5, rewrite=True)


def test_kept_outcome_prefers_a_retry_that_fixed_something():
    from engine.agents.delegation.acceptance import kept_outcome
    from engine.agents.delegation.outcome import SpecialistOutcome

    def first():
        return SpecialistOutcome("tcheck", report="first", status="finished", problems=["a", "b"], accepted=False)

    stopped = SpecialistOutcome("tcheck", report="closing", status="step_limit", steps=7, max_steps=7,
                                problems=["it stopped at its step limit before finishing", "a"])
    assert kept_outcome(first(), stopped) is stopped                     # one of two content problems fixed
    same = SpecialistOutcome("tcheck", report="closing", status="time_limit", steps=4, max_steps=7,
                             problems=["the time of the chat turn ran out before it finished", "a", "b"])
    kept = kept_outcome(first(), same)
    assert kept.report == "first" and kept.status == "finished" and kept.steps == 4 and kept.retried
    assert kept.problems[-1] == "its retry stopped before it fixed them (the time of the chat turn ran out before it " \
                                "finished)"
    finished = SpecialistOutcome("tcheck", report="second", status="finished", problems=["a", "b"])
    assert kept_outcome(first(), finished) is finished                   # a finished retry: as before


# --------------------------------------------------------------------------- #
# agent.delegation_rewrite_retry (off by default)
# --------------------------------------------------------------------------- #

def test_rewrite_retry_is_one_call_without_tools_also_with_fast_effort(services, tmp_path, monkeypatch,
                                                                      checked_agent):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    reads = _files(services, project, 1)
    fake.scripts = [reads[0], _answer("Report without the line.")]
    outcome = _run(services, project, _turn_state(effort="fast"))
    assert not outcome.retried and outcome.accepted is False              # off: fast effort never retries

    services.settings.agent.delegation_rewrite_retry = True
    asked = []

    async def rewrite(*args, **kwargs):                                    # AgentLoop.side_query, no tools
        asked.append(kwargs.get("tools"))
        return {"content": f"Report with {LINE}."}

    monkeypatch.setattr(services.ollama, "chat", rewrite)
    fake.scripts = [reads[0], _answer("Report without the line.")]
    start = len(seen)
    outcome = _run(services, project, _turn_state(effort="fast"))
    assert asked == [None] and len(seen) - start == 2                     # the run's two steps, then one side call
    assert outcome.retried and outcome.accepted is True and outcome.report == f"Report with {LINE}."


def test_a_rewrite_that_does_not_help_keeps_the_first_report(services, tmp_path, monkeypatch, checked_agent):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.delegation_rewrite_retry = True
    reads = _files(services, project, 1)

    async def rewrite(*args, **kwargs):
        return {"content": "Another report without the line."}

    monkeypatch.setattr(services.ollama, "chat", rewrite)
    fake.scripts = [reads[0], _answer("Report without the line.")]
    outcome = _run(services, project, _turn_state(effort="normal"))
    assert outcome.retried and outcome.accepted is False and outcome.report == "Report without the line."
    assert outcome.problems == [MISSING]


def test_a_kept_rewrite_is_in_the_transcript_a_continue_of_the_run_sees(services, tmp_path, monkeypatch,
                                                                         checked_agent):
    from engine.agents.specialists.specialist_runner import continue_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.delegation_rewrite_retry = True
    services.settings.agent.delegation_resume = True
    reads = _files(services, project, 1)

    async def rewrite(*args, **kwargs):                                    # AgentLoop.side_query
        return {"content": f"Report with {LINE}."}

    monkeypatch.setattr(services.ollama, "chat", rewrite)
    fake.scripts = [reads[0], _answer("Report without the line.")]
    turn = _turn_state(effort="normal")
    outcome = _run(services, project, turn)
    assert outcome.accepted is True and outcome.report == f"Report with {LINE}."
    kept = turn.kept_run(outcome.run_id)
    fake.scripts = [_answer("Follow-up done.")]
    start = len(seen)
    asyncio.run(continue_specialist(kept, "add the date", _context(services, project, turn)))
    messages = seen[start]["messages"]
    answers = [m["content"] for m in messages if m["role"] == "assistant" and not m.get("tool_calls")]
    assert answers == ["Report without the line.", f"Report with {LINE}."]   # the rewrite is the run's last answer
    after = json.dumps(messages[[m.get("content") for m in messages].index(answers[0]) + 1:], ensure_ascii=False)
    assert MISSING in after and after.index(MISSING) < after.index(f"Report with {LINE}.") < after.index("add the date")


# --------------------------------------------------------------------------- #
# The profile's labels of old records
# --------------------------------------------------------------------------- #

def test_old_step_limit_records_with_steps_left_count_as_the_turns_time():
    from engine.agents.delegation import offers

    rows = [{"agent": "tcheck", "status": "step_limit", "steps": 7, "max_steps": 16},
            {"agent": "tcheck", "status": "step_limit", "steps": 16, "max_steps": 16},
            {"agent": "tcheck", "status": "step_limit", "steps": 10, "max_steps": 16, "retried": True},
            {"agent": "tcheck", "status": "time_limit", "steps": 3, "max_steps": 16}]
    assert [offers.stop_status(row) for row in rows] == ["time_limit", "step_limit", "step_limit", "time_limit"]
    row = offers.delegation_rates([{"offers": [], "delegations": rows}])["agents"]["tcheck"]
    assert (row["step_limit"], row["time_limit"], row["incomplete"]) == (2, 2, 4)
    assert "| Time limit |" in offers.format_report([{"offers": [], "delegations": rows}])


# --------------------------------------------------------------------------- #
# agent.delegation_wrap_up_note (off by default)
# --------------------------------------------------------------------------- #

def test_a_delegated_run_is_told_the_chat_turns_time_only_when_on(services, tmp_path, monkeypatch, checked_agent):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _files(services, project, 0)
    services.settings.agent.chat_turn_seconds = 300

    def first_messages(on: bool) -> str:
        services.settings.agent.delegation_wrap_up_note = on
        turn = _turn_state(effort="normal")
        turn.chat_turn, turn.started = True, time.monotonic() - 290        # 10 s of 300 left
        fake.scripts = [_answer(f"Report with {LINE}.")]
        start = len(seen)
        asyncio.run(run_specialist_outcome("tcheck", "read the note", _context(services, project, turn)))
        return json.dumps(seen[start]["messages"], ensure_ascii=False)

    assert "[Turn budget]" not in first_messages(False)
    told = first_messages(True)
    assert "[Turn budget]" in told and "of the time budget left" in told
