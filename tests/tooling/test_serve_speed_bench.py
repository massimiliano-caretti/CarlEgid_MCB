"""
The chat serving speed bench (scripts/bench/serve_speed_bench.py), offline: no server, no model, no GPU.

  - every request of a scenario differs, long and tool from their first words (no prompt cache, no answer an n-gram
    draft could replay from the previous request), the warm-ups included, and the long ones keep the same size;
  - Ollama gets a tool call's arguments as an object (it refuses the OpenAI JSON text);
  - a tool call is good only with the right tool and the city of that request;
  - the passes of a target are joined into one summary, the good calls added up, a failing pass kept as its error;
  - the decode speed counts the tokens after the first one.
"""

from __future__ import annotations

import asyncio
import json

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import serve_speed_bench as sb  # noqa: E402


def test_requests_never_share_a_prefix():
    for name in sb.SCENARIOS:
        texts = [json.dumps(sb.scenario(name, n)) for n in range(12)]
        assert len(set(texts)) == 12, name                                # short: a different question each time
        if name != "short":
            assert len({text[:80] for text in texts}) == 12, name            # differs from its first words
    sizes = {len(sb.scenario("long", n)[0]["content"]) for n in range(6)}
    assert max(sizes) - min(sizes) < 0.02 * max(sizes)


def test_ollama_tool_arguments_are_objects_and_good_calls():
    calls = [{"name": "get_weather", "arguments": '{"city": "Lyon"}'}]
    follow = sb.tool_follow_up(sb.scenario("tool", 2), calls)
    assert follow[-1]["role"] == "tool" and follow[-2]["tool_calls"][0]["function"]["arguments"] == '{"city": "Lyon"}'
    assert sb.as_ollama(follow)[-2]["tool_calls"][0]["function"]["arguments"] == {"city": "Lyon"}
    assert sb.good_call(calls, "Lyon") and not sb.good_call(calls, "Turin")
    assert not sb.good_call([{"name": "other", "arguments": '{"city": "Lyon"}'}], "Lyon")
    assert not sb.good_call([{"name": "get_weather", "arguments": "{broken"}], "Lyon") and not sb.good_call(None, "x")


class FakeTarget:
    def __init__(self):
        self.seen = []

    async def chat(self, messages, tools, max_tokens):
        self.seen.append(json.dumps(messages))
        calls = [{"name": "get_weather", "arguments": json.dumps({"city": messages[-1]["content"].split()[-3]})}] \
            if tools and messages[-1]["role"] == "user" else None
        return sb.Sample(0.1, 1.1, 21, 300, 300 if messages[-1]["role"] == "user" else 40, calls, 20.0)


def test_measure_and_merge(monkeypatch):
    monkeypatch.setattr(sb, "gpu_state", lambda: {"temp_c": 60, "sm_mhz": 1800})
    target = FakeTarget()
    passes = []
    for number in range(2):
        result = asyncio.run(sb.measure(target, ["short", "tool"], 3, 64, number * 3, (99, 0)))
        passes.append({"pass": number, "target": "fake", "result": result})
    passes.append({"pass": 2, "target": "broken", "result": {"error": "RuntimeError: down"}})
    assert len(set(target.seen)) == len(target.seen)                     # no request repeated, warm-ups included
    joined = sb.merge(passes)
    assert joined["broken"] == {"error": "RuntimeError: down"}
    fake = joined["fake"]
    assert fake["tool"]["good_calls"] == "6/6" and fake["short"]["summary"]["n"] == 6
    assert fake["tool_follow_up"]["summary"]["prompt_read"] == 40
    assert fake["short"]["summary"]["decode_tps"] == 20.0 and fake["short"]["summary"]["temp_c"] == 60
    assert "| fake | tool | " in sb.table({"targets": joined}) and "error: RuntimeError" in sb.table({"targets": joined})
