"""
prefix_break (I218 P1-8 a): the first step call of a turn says why the previous turn's cached prompt could not be
continued (measured 2026-10-23: 5 of 50 same-model turn pairs kept it; tools 26, system 23, history 15, num_ctx 11).
Without a previous request in memory the cause is named (engine/agents/runs/prefix_memory.py, INF-3): a new chat,
another model or label, a request evicted from the list, or a restart compared with the request saved before it.
"""

from __future__ import annotations

import pytest

from engine.agents.runs import prefix_memory, turn_trace
from engine.agents.runs.turn_trace import TurnTrace

SYSTEM = {"role": "system", "content": "You are CarlEgid."}
TOOLS = [{"type": "function", "function": {"name": "read_file"}}]


@pytest.fixture(autouse=True)
def fresh():
    turn_trace._last_requests.clear()
    prefix_memory.forget()
    yield
    turn_trace._last_requests.clear()
    prefix_memory.forget()


def _turn(tmp_path, messages, tools=TOOLS, num_ctx=40960, label=None, steps=1, chat="c1", model="m"):
    trace = TurnTrace(tmp_path / "traces", chat, mode="always", label=label)
    records = [trace.record_call(model=model, options={"num_ctx": num_ctx}, messages=messages, tools=tools)
               for _ in range(steps)]
    trace.flush()
    return [r.get("prefix_break") for r in records]


def test_each_reason_of_a_broken_prefix(tmp_path):
    first = [SYSTEM, {"role": "user", "content": "ciao"}]
    assert _turn(tmp_path, first, steps=2) == [{"reasons": ["new_chat"], "shared": 0, "previous": 0}, None]
    second = first + [{"role": "assistant", "content": "Ciao!"}, {"role": "user", "content": "come va?"}]
    assert _turn(tmp_path, second)[0] == {"reasons": ["none"], "shared": 2, "previous": 2}
    trimmed = [SYSTEM, {"role": "user", "content": "[summary]"}, *second[2:]]
    assert _turn(tmp_path, trimmed)[0] == {"reasons": ["history"], "shared": 1, "previous": 4}
    other_system = [{"role": "system", "content": "You are CarlEgid (memory updated)."}, *trimmed[1:]]
    assert _turn(tmp_path, other_system, tools=TOOLS * 2, num_ctx=65536)[0]["reasons"] == ["tools", "num_ctx", "system"]


def test_agents_and_chats_are_compared_with_their_own_requests(tmp_path):
    messages = [SYSTEM, {"role": "user", "content": "ciao"}]
    _turn(tmp_path, messages)
    assert _turn(tmp_path, [{"role": "system", "content": "Specialist."}], label="bio")[0]["reasons"] == ["new_chat"]
    assert _turn(tmp_path, messages, chat="c2")[0]["reasons"] == ["new_chat"]
    assert _turn(tmp_path, messages + [{"role": "user", "content": "e poi?"}])[0]["reasons"] == ["none"]


CHAT = [SYSTEM, {"role": "user", "content": "ciao"}, {"role": "assistant", "content": "Ciao!"}]


def test_after_a_restart_the_request_is_compared_with_the_one_saved_before_it(tmp_path):
    _turn(tmp_path, CHAT)
    turn_trace._last_requests.clear()                       # the engine restarted: nothing in memory
    later = CHAT + [{"role": "user", "content": "come va?"}]
    assert _turn(tmp_path, later)[0] == {"reasons": ["restart", "none"], "shared": 3, "previous": 3}
    turn_trace._last_requests.clear()
    assert _turn(tmp_path, later + [{"role": "user", "content": "e poi?"}], tools=TOOLS * 2)[0]["reasons"] == [
        "restart", "tools"]
    saved = list((tmp_path / "prompt_state").rglob("*.prefix.json"))
    assert len(saved) == 1                                   # one file per chat, label and model, in the prompt state


def test_another_model_or_label_and_an_eviction_are_named(tmp_path):
    _turn(tmp_path, CHAT)
    assert _turn(tmp_path, CHAT, model="other")[0]["reasons"] == ["model"]
    assert _turn(tmp_path, CHAT, label="bio")[0]["reasons"] == ["label"]
    for number in range(turn_trace.PREFIX_CHATS + 1):       # 65 other chats push c1's requests out of the list
        _turn(tmp_path, CHAT, chat=f"other-{number}")
    assert _turn(tmp_path, CHAT + [{"role": "user", "content": "di nuovo"}])[0]["reasons"] == ["evicted", "none"]


def test_unknown_only_when_nothing_is_known(tmp_path):
    trace = TurnTrace(None, "c9", mode="always")            # no folder: nothing saved or read
    record = trace.record_call(model="m", options={"num_ctx": 4096}, messages=CHAT, tools=TOOLS)
    assert record is None or record.get("prefix_break", {}).get("reasons") == ["unknown"]
    assert turn_trace.prefix_break(("c9", "", "m"), "t", 4096, CHAT, True)["reasons"] == ["unknown"]
