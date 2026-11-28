"""
TODO I3: fresh restart from a task summary when the context saturates again (engine/agents/loop/fresh_restart.py,
agent.fresh_restart: off by default).

Fake model clients only (the harness of tests/unit/agents/loop/test_agent_robustness.py: real AgentLoop, PersistentTranscript and
ContextBuilder with a small context, scripted tool steps):
  - off (default): no restart, the stacked task-state compactions of today;
  - on: the first trim compacts, the following ones restart the window as  system | restart summary | latest step,
    the summary carries the request verbatim, the durable state and the model's latest summary; requests between two
    restarts extend each other (prefix cache); every request fits; MULTI-TURN: a second turn of the same chat too;
  - the summary is built from the task-store export (requirements, attempts, files, side effects; never from the
    stored compaction summaries), capped without losing the request;
  - at most MAX_RESTARTS per turn, then compaction; a transcript that cannot restart keeps the compaction.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import fresh_restart as fr
from engine.agents.loop.task_state_compactor import TASK_STATE_LABEL
from engine.agents.runs.transcripts import EphemeralTranscript
from engine.llm.context.context_builder import WindowState, estimate_tokens, plan_window, reply_reserve, restart_at
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.agents.loop.test_agent_robustness import NUM_CTX, SUMMARY, fill_history, harness, is_extension, run_turn  # noqa: F401

REQUEST = "Read all the files of the project and explain them."


async def run_turn_with_request(h, user_text, tool_steps):
    """run_turn, with the request of the turn known to the loop (the chat runner sets it via prepare_requirements)."""
    from engine.agents.loop.agent_loop import AgentLoop

    original = AgentLoop.run

    async def run_with_request(self):
        self._request_text = user_text
        return await original(self)

    AgentLoop.run = run_with_request
    try:
        return await run_turn(h, user_text, tool_steps)
    finally:
        AgentLoop.run = original


def restart_requests(requests):
    return [r for r in requests if any(str(m.get("content") or "").startswith(fr.RESTART_LABEL)
                                       for m in r["messages"])]


def test_off_by_default_keeps_the_stacked_compactions(harness):
    h = harness
    assert h.services.settings.agent.fresh_restart is False
    fill_history(h)
    loop, final = asyncio.run(run_turn_with_request(h, REQUEST, tool_steps=30))
    assert final.startswith("Done") and loop.compactions >= 2 and loop.restarts == 0
    assert not restart_requests(h.fake.requests)


def test_on_restarts_from_the_summary_after_the_first_compaction_in_two_turns(harness):
    h = harness
    h.services.settings.agent.fresh_restart = True
    h.services.settings.agent.trace = "always"
    fill_history(h)
    for turn in range(2):                                 # multi-turn: the same chat, a new loop per turn
        h.fake.requests.clear()
        loop, final = asyncio.run(run_turn_with_request(h, f"{REQUEST} (turn {turn + 1})", tool_steps=30))
        requests = h.fake.requests
        assert final.startswith("Done") and len(requests) == 31 and len(h.executed) == 30 * (turn + 1)
        # first trim of the turn: a compaction; later trims: restarts (never two stacked compactions)
        assert loop.compactions == 1 and 1 <= loop.restarts <= fr.MAX_RESTARTS
        # (the restart summary of turn 1 stays at the head of the window until the next trim of turn 2, exactly as a
        # task-state summary does today: the window only changes at trims)
        restarted = [r for r in restart_requests(requests) if f"(turn {turn + 1})" in r["messages"][1]["content"]]
        assert restarted
        for request in restarted:
            messages = request["messages"]
            assert messages[0]["role"] == "system"
            note = messages[1]["content"]
            assert messages[1]["role"] == "user" and note.startswith(fr.RESTART_LABEL)
            assert f"Request of the user:\n{REQUEST} (turn {turn + 1})" in note
            assert "Your latest summary of the task:" in note and SUMMARY in note
            assert TASK_STATE_LABEL not in note
        # right at a restart: only the latest step (its assistant call and the tool results that followed)
        first = restarted[0]["messages"]
        assert first[2]["role"] == "assistant" and all(m["role"] == "tool" for m in first[3:]) and len(first) <= 5
        # between two boundaries every request extends the previous one (prefix cache), and all fit the context
        boundaries = [i for i in range(1, len(requests))
                      if not is_extension(requests[i - 1]["messages"], requests[i]["messages"])]
        assert len(boundaries) <= len(requests) // 3
        tools_tokens = loop._tools_tokens()
        for request in requests:
            used = sum(estimate_tokens(m) for m in request["messages"]) + tools_tokens
            assert used + reply_reserve(NUM_CTX) <= NUM_CTX + 4 * len(request["messages"])
        kinds = loop.trace.path.read_text()
        assert '"fresh_restart"' in kinds


def test_restart_note_from_the_exported_state():
    exported = {"request": "stored request", "state": {
        "requirements": {"items": [{"id": 1, "text": "average([]) returns 0.0", "status": "pending"}]},
        "attempts": {"attempts": [{"kind": "command", "tool": "run_tests", "target": "pytest", "ok": False,
                                   "signature": "ZeroDivisionError", "failures": 1}], "resets": 0},
        "files_changed": ["calc.py"],
        "side_effects": [{"tool": "run_shell", "arguments": "{\"command\": \"git commit\"}", "ok": True,
                          "result": "committed"}],
        "compaction": {"summaries": ["an OLD stacked summary"]},
    }}
    note = fr.restart_note("", exported, f"{TASK_STATE_LABEL}\nfresh model summary", max_tokens=2000)
    assert note.startswith(fr.RESTART_LABEL) and "Request of the user:\nstored request" in note
    for expected in ("average([]) returns 0.0 [pending]", "run_tests pytest -> FAILED (1 failing): ZeroDivisionError",
                     "calc.py", "ALREADY DONE", "fresh model summary"):
        assert expected in note
    assert "OLD stacked summary" not in note and TASK_STATE_LABEL not in note
    # The loop's own request wins over the stored one; a tight cap trims the durable state, never the request
    tight = fr.restart_note("the real request " * 20, exported, "summary " * 30, max_tokens=10)
    assert ("the real request " * 20).strip() in tight and tight.rstrip().endswith(("summary", "[...]")) \
        and "summary summary" in tight


def test_exported_state_without_a_recorder_comes_from_the_loop(tmp_path):
    from engine.agents.strategy.attempts import AttemptsLog

    attempts = AttemptsLog()
    attempts.observe({"name": "run_tests", "arguments": {}}, SimpleNamespace(
        ok=False, output="Tests (pytest): THERE ARE FAILURES - 1 passed, 1 failed, 0 errors, 0 skipped"))
    loop = SimpleNamespace(task_recorder=None, requirements=None, attempts=attempts,
                           modified_files=[tmp_path / "calc.py"], last_test_ok=False)
    exported = fr.exported_state(loop)
    assert exported["state"]["files_changed"] == [str(tmp_path / "calc.py")]
    assert exported["state"]["verification"]["summary"]["tests_status"] == "failed"
    assert "attempts" in exported["state"]


def test_exported_state_uses_the_task_store_export(services):
    from engine.agents.runs.task_store import TaskRecorder, TaskStore

    store = TaskStore(services.database)
    conversation = services.conversations.create_conversation()
    run_id = store.begin_run(conversation["id"], None, request_text="Fix calc.py")
    recorder = TaskRecorder(store, run_id, conversation["id"])
    loop = SimpleNamespace(task_recorder=recorder, requirements=None, attempts=None, modified_files=[],
                           debug=None, verification=None, last_test_ok=None, _analysis="")
    exported = fr.exported_state(loop)
    assert exported["format"] == "carlegid-task-state" and exported["request"] == "Fix calc.py"


def test_window_restart_mechanics():
    state = WindowState(cut_seq=10, task_state="old", task_state_seq=10, initialized=True)
    assert not restart_at(state, None, "note") and not restart_at(state, 5, "note") and not restart_at(state, 12, "")
    assert restart_at(state, 12, "note") and (state.cut_seq, state.task_state_seq, state.task_state) == (12, 12, "note")
    pairs = [({"seq": seq, "role": role}, {"role": role, "content": f"m{seq}"})
             for seq, role in ((11, "tool"), (12, "assistant"), (13, "tool"))]
    window = plan_window(pairs, 10_000, state)
    assert [m["content"] for _, m in window] == ["note", "m12", "m13"]

    transcript = EphemeralTranscript("the task", 8192)
    model = ModelInfo(name="m", capabilities=["tools"])
    assert not transcript.restart_window(model, "note")                  # nothing to restart from yet
    transcript.add_assistant("", "", [{"name": "read_file", "arguments": {}}], "m", "a1")
    transcript.add_tool_result({"name": "read_file"}, "content", [])
    transcript.add_assistant("", "", [{"name": "read_file", "arguments": {}}], "m", "a2")
    transcript.add_tool_result({"name": "read_file"}, "content 2", [])
    assert transcript.restart_window(model, "restart note")
    messages = asyncio.run(transcript.build_messages("system", model, 8192))
    assert [m["role"] for m in messages] == ["system", "user", "user", "assistant", "tool"]
    assert messages[1]["content"] == "the task" and messages[2]["content"] == "restart note"
    assert messages[-1]["content"] == "content 2"


def test_due_and_the_restart_limit():
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(fresh_restart=True)))
    loop = SimpleNamespace(_services=services, compactions=0, restarts=0)
    assert not fr.due(loop)                               # the first trim of a turn is a compaction
    loop.compactions = 1
    assert fr.due(loop)
    loop.restarts = fr.MAX_RESTARTS
    assert not fr.due(loop)                               # then compactions again
    services.settings.agent.fresh_restart = False
    loop.restarts = 0
    assert not fr.due(loop)


def test_a_transcript_that_cannot_restart_keeps_the_compaction():
    class NoRestart:
        def restart_window(self, model, note):
            return False

    async def rebuild():
        raise AssertionError("not rebuilt")

    loop = SimpleNamespace(_transcript=NoRestart(), _config=SimpleNamespace(model=None), task_recorder=None,
                           requirements=None, attempts=None, modified_files=[], last_test_ok=None, restarts=0)
    assert asyncio.run(fr.restart(loop, WindowState(budget=4000), "summary", rebuild)) is None and loop.restarts == 0
