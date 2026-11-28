"""
TODO I220 P1 g: the task ledger survives compactions, fresh restarts and crash resumes whole (agent.task_ledger).

Regression: a long turn (real AgentLoop, PersistentTranscript and ContextBuilder with a small context, fake model:
the harness of test_agent_robustness.py) is compacted and restarted; every requirement, invariant and open assumption
is in every request after the first trim, in the restart note, in the durable task state and in the resumed loop.
Off by default: no request carries a ledger.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import fresh_restart as fr
from engine.agents.loop.task_state_compactor import TASK_STATE_LABEL
from engine.coding.turn.task_ledger import ASSUMPTION, INVARIANT, REQUIREMENT, TaskLedger
from tests.unit.agents.loop.test_agent_robustness import fill_history, harness, run_turn  # noqa: F401

REQUEST = "Read all the files of the project and explain them."
MUST_KEEP = [(REQUIREMENT, f"requirement number {n}: explain module_{n}.py in two sentences") for n in range(1, 11)]
MUST_KEEP += [(INVARIANT, "never edit a file"), (INVARIANT, "keep the public API of module_1.py"),
              (ASSUMPTION, "the project is Python 3.11"), (ASSUMPTION, "module_7.py is generated code")]


def _ledger() -> TaskLedger:
    ledger = TaskLedger()
    for kind, text in MUST_KEEP:
        ledger.add(kind, text)
    for n in range(30):                                   # bulky capped entries: they yield, the must-keep never
        ledger.add("E", f"run_tests tests/test_{n}.py " + "detail " * 20, "passed")
    return ledger


async def _run(h, tool_steps: int, with_ledger: bool = True):
    from engine.agents.loop.agent_loop import AgentLoop

    original = AgentLoop.run

    async def run_with_ledger(self):
        self._request_text = REQUEST
        if with_ledger:
            self.task_ledger = _ledger()
        return await original(self)

    AgentLoop.run = run_with_ledger
    try:
        return await run_turn(h, REQUEST, tool_steps)
    finally:
        AgentLoop.run = original


def _task_state_messages(requests) -> list[str]:
    found = []
    for request in requests:
        for message in request["messages"]:
            content = str(message.get("content") or "")
            if content.startswith((TASK_STATE_LABEL, fr.RESTART_LABEL)):
                found.append(content)
    return found


def _all_kept(text: str) -> bool:
    return all(entry in text for _, entry in MUST_KEEP)


def test_off_by_default_no_request_carries_a_ledger(harness):
    h = harness
    assert h.services.settings.agent.task_ledger is False
    assert h.services.settings.agent.debug_experiment_gate == "off"
    fill_history(h)
    loop, _ = asyncio.run(_run(h, tool_steps=12, with_ledger=False))
    assert loop.task_ledger is None and loop.debug_board is None
    assert not any("Task ledger" in str(m.get("content")) for r in h.fake.requests for m in r["messages"])


def test_compaction_and_fresh_restart_keep_every_requirement(harness):
    h = harness
    h.services.settings.agent.fresh_restart = True
    fill_history(h)
    loop, final = asyncio.run(_run(h, tool_steps=30))
    assert final.startswith("Done") and loop.compactions >= 1 and loop.restarts >= 1
    states = _task_state_messages(h.fake.requests)
    assert states and all(_all_kept(state) for state in states)
    restarted = [s for s in states if s.startswith(fr.RESTART_LABEL)]
    assert restarted and all(s.count("Task ledger, version") == 1 for s in restarted)   # the newest block only
    # the requests after the first trim all see the whole must-keep list
    first = next(i for i, r in enumerate(h.fake.requests) if _task_state_messages([r]))
    assert all(_all_kept(" ".join(str(m.get("content")) for m in r["messages"])) for r in h.fake.requests[first:])


def test_a_crash_resume_restores_the_whole_ledger(harness):
    from engine.agents.runs.task_store import TaskRecorder, TaskStore, restore_into_loop, resume_section

    h = harness
    fill_history(h)
    loop, _ = asyncio.run(_run(h, tool_steps=12))
    store = TaskStore(h.services.database)
    run_id = store.begin_run(h.conversation_id, None, request_text=REQUEST)
    TaskRecorder(store, run_id, h.conversation_id).checkpoint(loop)     # the step boundary of the crashed turn
    saved = store.export_state(run_id)
    assert saved["state"]["ledger"]["entries"]
    note = resume_section(saved)
    assert _all_kept(note)
    resumed = SimpleNamespace(task_ledger=TaskLedger(), requirements=object(), attempts=None, debug=None,
                              debug_board=None, _ctx=SimpleNamespace(conversation_id=""))
    assert "ledger" in restore_into_loop(resumed, saved)
    assert _all_kept("\n".join(e.text for e in resumed.task_ledger.must_keep()))


def test_the_restart_note_never_trims_the_must_keep_entries():
    ledger = _ledger()
    loop = SimpleNamespace(task_ledger=ledger, requirements=None)
    from engine.agents.loop.task_ledger_hooks import preserve

    note = fr.restart_note("request", {"state": {"ledger": ledger.to_state(), "files_changed": ["x.py"] * 400}},
                           "summary", max_tokens=10)
    assert "Task ledger" not in note                      # the capped body never carries it
    assert _all_kept(preserve(loop, note))
