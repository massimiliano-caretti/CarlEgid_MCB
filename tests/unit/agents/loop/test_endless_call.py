"""
A tool call that never ends (engine/agents/loop/endless_call.py). Trial 2026-12-31: one call of qwen3.5:9b was still being
written after 12,506 tokens and 9 minutes, and nothing showed it.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import cut_call, endless_call
from engine.llm.backends.ollama_call_options import LIMIT_ONLY

ROOT = Path(__file__).resolve().parents[4]
NODE = '[node name="Coin" type="Area2D" parent="."]\nposition = Vector2(100, 100)\nshape = SubResource("1")\n\n'


def stopped_at(text: str, size: int = 7) -> int | None:
    """Characters read before the watch stops the call (None = never), the arguments in pieces as a backend sends them."""
    watch, raw = endless_call.Watch(), json.dumps({"path": "a.tscn", "content": text}, ensure_ascii=False)
    for start in range(0, len(raw), size):
        if watch.feed({"tool_call_delta": [{"index": 0, "arguments": raw[start:start + size]}]}):
            assert watch.reason
            return start + size
    return None


@pytest.mark.parametrize("size", [1, 7, 64])
def test_a_loop_is_stopped_after_a_thousand_tokens(size):
    assert 3000 <= stopped_at("start of the file\n" + NODE * 300, size) < 5000


def test_endless_blank_space_is_a_loop():
    assert stopped_at("x" + " " * 9000) is not None


@pytest.mark.parametrize("text", [
    NODE * 8,                                                                       # the same block eight times: a file
    "".join(NODE.replace("Coin", f"Coin{i}") for i in range(300)),                  # similar, never equal
    "0, 0, 0, 0,\n" * 2000, "| TBD | TBD |\n" * 900, "<td></td>" * 1000, "QUJD" * 2000])        # data
def test_files_and_data_are_not_loops(text):
    assert stopped_at(text) is None


@pytest.mark.parametrize("name", ["CHANGELOG.md", "config/settings.yaml", "interface/css/chat.css", "interface/index.html"])
def test_the_project_s_own_files_are_not_loops(name):
    assert stopped_at((ROOT / name).read_text(encoding="utf-8")[:300_000], 50) is None


def test_each_call_has_its_own_text():
    watch, half = endless_call.Watch(), json.dumps(NODE * 18)
    assert not watch.feed({"tool_call_delta": [{"index": 0, "arguments": half}]})
    assert not watch.feed({"tool_call_delta": [{"index": 1, "arguments": half}]})
    assert not watch.feed({"content": "text"})


# --------------------------------------------------------------------------- #
# The ceiling
# --------------------------------------------------------------------------- #

def loop_with(ceiling=10_240, source="ollama", name="qwen3.5:9b", tools=("write_file",), note="off"):
    agent = SimpleNamespace(step_output_ceiling=ceiling, cut_call_note=note)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), _tools=dict.fromkeys(tools),
                           _config=SimpleNamespace(model=SimpleNamespace(name=name, source=source), coding=False),
                           _trace=SimpleNamespace(event=lambda *a, **k: None))


def test_a_step_that_may_call_a_tool_has_a_ceiling():
    options = {"num_ctx": 36864}
    assert endless_call.with_ceiling(loop_with(), options, False) == {
        "num_ctx": 36864, "num_predict": 10_240, LIMIT_ONLY: True}                              # never a reason for room
    assert endless_call.with_ceiling(loop_with(), options, True)["num_predict"] == 20_480        # the reasoning is seen
    assert endless_call.with_ceiling(loop_with(), {"num_predict": 20_480}, False)["num_predict"] == 10_240   # a retry
    assert options == {"num_ctx": 36864}


@pytest.mark.parametrize("loop, options", [
    (loop_with(ceiling=0), {}), (loop_with(source="remote"), {}), (loop_with(name="big-model:cloud"), {}),
    (loop_with(tools=()), {}), (loop_with(), {"num_predict": 900})])
def test_the_options_are_the_same_when_it_does_not_apply(loop, options):
    assert endless_call.with_ceiling(loop, options, False) is options


def test_a_call_cut_at_the_ceiling_is_asked_for_in_pieces():
    turn = SimpleNamespace(done_reason="length", eval_count=10_240, prompt_eval_count=9_900, content="Now the scene.",
                           thinking="", tool_calls=[], unparsed_calls=0, call_failed=False)
    loop, options = loop_with(), {"num_ctx": 36864}
    assert cut_call.hidden(loop, turn, options)
    said = cut_call.note(loop, turn, options)
    assert "10240 tokens" in said and f"{cut_call.ENDLESS_PIECE} tokens" in said
    turn.eval_count = 4_000                                   # another limit: agent.cut_call_note decides, off here
    assert not cut_call.hidden(loop, turn, options) and cut_call.note(loop, turn, options) == ""


def test_prose_cut_at_the_ceiling_is_prose():
    turn = SimpleNamespace(done_reason="length", eval_count=10_240, prompt_eval_count=900, content="word " * 9000,
                           thinking="", tool_calls=[], unparsed_calls=0, call_failed=False)
    assert not cut_call.hidden(loop_with(), turn, {"num_ctx": 65536})
