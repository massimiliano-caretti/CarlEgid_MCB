"""
Fault injection (f): a long session on a long chat.

A chat of 1000 stored messages, then 30 more turns on it (a tool call every fifth turn). Nothing grows without bound:
every prompt fits the model's window (the old history is trimmed, never sent whole), the prompt size stays flat
from turn to turn, the time of a turn does not grow with the turn number, the traced memory of the process grows
by a bounded amount, every turn ends without an error and every message is stored.

The bounds are generous on purpose (a loaded CI machine): a fake model answers at once, so a turn measures only the
engine's own work (about 0.2 s here; the first turn of a process loads its modules, about 4 s).
"""

from __future__ import annotations

import asyncio
import gc
import statistics
import time
import tracemalloc

import pytest

from engine.agents.chat.runner import ChatRunner
from engine.llm.context.context_builder.tokens import estimate_tokens
from tests.support.fault_turns import drain, of_type, offline_turns, request
from tests.unit.agents.runs.test_crash_resume import tool_call_chunk

HISTORY_PAIRS = 500                   # 1000 stored messages
TURNS = 30
ANSWER = "A reasonably long answer sentence about the project. " * 12
MEMORY_GROWTH_MB = 32                 # turn 10 -> turn 30 (measured: about 5 MB, mostly the chat's own search index)


class PromptLog:
    """The fake model: a final answer (a read_file call first on every fifth turn); records every prompt."""

    def __init__(self, services):
        self.prompts: list[tuple[list[dict], int]] = []
        self.turn = 0
        services.ollama.chat_stream = self

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.prompts.append((messages, int((options or {}).get("num_ctx") or 0)))
        tool_step = self.turn % 5 == 4 and not any(m.get("role") == "tool" for m in messages[-3:])
        chunk = (tool_call_chunk("read_file", {"path": "notes.txt"}) if tool_step
                 else {"message": {"content": f"{ANSWER}(turn {self.turn})"}, "done": True})

        async def stream():
            yield chunk
        return stream()


@pytest.fixture()
def long_chat(services):
    offline_turns(services, [], tools=("read_file",))
    chat = services.conversations.create_conversation()
    for index in range(HISTORY_PAIRS):
        services.conversations.add_message(chat["id"], "user", f"Question {index}: " + "tell me something " * 10)
        services.conversations.add_message(chat["id"], "assistant", f"Answer {index}: " + "here it is " * 30,
                                           model="m-test")
    return chat["id"]


def test_thirty_turns_on_a_thousand_message_chat_stay_bounded(services, long_chat):
    log = PromptLog(services)
    runner = ChatRunner(services)
    seconds, prompt_tokens, traced = [], [], {}
    tracemalloc.start()
    try:
        for turn in range(TURNS):
            log.turn = turn
            started = time.monotonic()
            events = asyncio.run(drain(runner.stream_turn(request(f"Turn {turn}: go on", conversation_id=long_chat))))
            seconds.append(time.monotonic() - started)
            assert events[-1]["type"] == "done" and not of_type(events, "error"), f"turn {turn}"
            sent, num_ctx = log.prompts[-1]
            tokens = sum(estimate_tokens(message) for message in sent)
            assert num_ctx and tokens <= num_ctx, f"turn {turn}: {tokens} tokens for a {num_ctx} window"
            prompt_tokens.append(tokens)
            if turn in (10, TURNS - 1):
                gc.collect()
                traced[turn] = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()

    stored = services.conversations.list_messages(long_chat)
    assert len([m for m in stored if m["role"] == "user"]) == HISTORY_PAIRS + TURNS      # nothing lost
    assert f"(turn {TURNS - 1})" in stored[-1]["content"]
    # the old history is trimmed: the first exchanges never reach the prompt of a late turn
    late = "\n".join(str(m.get("content") or "") for m in log.prompts[-1][0])
    assert "Question 0:" not in late and "Turn 28: go on" in late
    # flat prompt: the last ten turns are no larger than the window allows and no larger than the first ten, give or take
    assert max(prompt_tokens[-10:]) <= 1.25 * max(prompt_tokens[:10])
    # flat time: no turn after the warm-up is far slower than the typical one
    typical = statistics.median(seconds[1:])
    assert max(seconds[1:]) <= max(3.0, 6 * typical), seconds
    assert statistics.median(seconds[-10:]) <= max(1.0, 2.5 * statistics.median(seconds[1:11])), seconds
    growth_mb = (traced[TURNS - 1] - traced[10]) / 2 ** 20
    assert growth_mb < MEMORY_GROWTH_MB, f"{growth_mb:.1f} MB traced memory added in {TURNS - 11} turns"
