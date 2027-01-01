"""
PERF-1b in the chat runner (post_turn._update_summary): the update after a turn goes through the chat's queue
(ShortTermMemory.serial_update), and memory.next_cut_with_request (off) predicts the next cut with a stand-in for the
next request and the session index's room, as the next turn start cuts.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.chat.runner import ChatRunner
from engine.llm.context.context_builder.window import ContextSplit, WindowState, session_index_reserve
from engine.memory.short_term_memory import ShortTermMemory


def test_the_updates_after_two_turns_never_run_side_by_side(services, monkeypatch):
    runner = ChatRunner(services)
    services.short_term_memory = ShortTermMemory(None, None, "m")
    running, most, done = [0], [0], []

    async def fold_and_prepare(conversation_id, transcript, model, build_prompt, tools):
        running[0] += 1
        most[0] = max(most[0], running[0])
        await asyncio.sleep(0.01)
        running[0] -= 1
        done.append(transcript)

    monkeypatch.setattr(runner, "_fold_and_prepare", fold_and_prepare)
    model = SimpleNamespace(name="m")

    async def go():
        await asyncio.gather(*(runner._update_summary("chat", turn, model, None, []) for turn in ("t1", "t2")))

    asyncio.run(go())
    assert done == ["t1", "t2"] and most[0] == 1


def test_a_failed_update_is_logged_and_the_next_one_runs(services, monkeypatch, caplog):
    runner = ChatRunner(services)
    services.short_term_memory = ShortTermMemory(None, None, "m")
    done = []

    async def fold_and_prepare(conversation_id, transcript, model, build_prompt, tools):
        if transcript == "t1":
            raise RuntimeError("broken")
        done.append(transcript)

    monkeypatch.setattr(runner, "_fold_and_prepare", fold_and_prepare)
    model = SimpleNamespace(name="m")

    async def go():
        await asyncio.gather(*(runner._update_summary("chat", turn, model, None, []) for turn in ("t1", "t2")))

    asyncio.run(go())
    assert done == ["t2"] and "Summary update after the turn failed" in caplog.text


class Builder:
    """The context builder's calls of the update, recorded (the window of the chat has a session index)."""

    def __init__(self):
        self.states = {}
        self.splits = []

    def window_state(self, key, model_name):
        if key not in self.states:
            self.states[key] = WindowState(cut_seq=3, initialized=True, session_index="- earlier: files")
        return self.states[key]

    def history_budget(self, model, system_prompt, num_ctx):
        return 5000

    async def convert_and_split(self, history, model, budget, **kwargs):
        self.splits.append((list(history), budget, kwargs))
        return ContextSplit(kept=[], dropped_stored=[m for m in history if m["seq"] < 5])


@pytest.mark.parametrize("on", [False, True])
def test_the_next_cut_is_predicted_with_a_next_request_when_on(services, monkeypatch, on):
    services.settings.memory.next_cut_with_request = on
    runner = ChatRunner(services)
    builder = Builder()
    history = [{"seq": seq, "role": "user" if seq % 2 else "assistant", "content": f"m{seq}", "id": f"i{seq}"}
               for seq in range(1, 9)]
    prepared = []

    class Memory:
        def needs_update(self, conversation_id, dropped):
            return bool(dropped)

        async def summary_for(self, *args, **kwargs):
            return ""

        async def prepare_next(self, conversation_id, will_drop, main_model=None):
            prepared.append([m["seq"] for m in will_drop])
            return True

    services.context_builder, services.short_term_memory = builder, Memory()

    async def planned_context(model, parts, tools, reply_tokens):
        return 8192, 200

    async def build_prompt():
        return SimpleNamespace(stable="system")

    monkeypatch.setattr(runner, "_planned_context", planned_context)
    transcript = SimpleNamespace(_history=lambda: history, pin_decisions=False)
    asyncio.run(runner._update_summary("chat", transcript, SimpleNamespace(name="m"), build_prompt, []))
    predicted, budget, kwargs = builder.splits[-1]
    base = 5000 - 600 - 200                                  # SUMMARY_TOKEN_RESERVE and the turn's reserve
    if on:
        assert predicted[:-1] == history and predicted[-1]["id"] == "#next-request"
        assert predicted[-1]["seq"] == 9 and not predicted[-1]["content"]
        assert budget == base - session_index_reserve(base)
    else:
        assert predicted == history and budget == base
    assert kwargs["state_key"] == "chat#next-turn" and kwargs["turn_start"] is True
    assert prepared == [[1, 2, 3, 4]]                        # the stand-in never in what is folded
